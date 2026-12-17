#!/usr/bin/env python3
"""Dual-end verification: original Linux 2.0.60 vs rebuilt player-build.

Executes BOTH:
  1. Unmodified original Linux binary (`.reference/game/libgraphwarrust.so` +
     `.reference/game/Graphwar.pck` inside `.reference/godot/Godot_v4.7.2-stable_linux.x86_64`)
  2. Real rebuilt `player-build` library (`cargo build --frozen --release -p gw2-rebuild
     --lib --no-default-features --features player-build`) staged into an isolated copy of
     `client/` with assets verified and extracted from the exact same `Graphwar.pck`

under identical viewport (`1920x1160`), OpenGL3 software renderer (`Xvfb` + Mesa `llvmpipe`),
isolated per-run temporary `HOME` / XDG directories under `.agent-work/dual-end-pilot/`,
loopback-only network namespace (`{n for _, n in socket.if_nameindex()} == {'lo'}`), and
identical campaign policy scripts across four random-spawn campaign flow scenarios
(`comparison_mode = "same_policy_flow"`):

  - `level7_auto_restart`: `level_7` (`turn_limit=1`, `save_init="level_6"`) miss (`sqrt(x)`)
    -> turn-limit exhaustion `EndGamePopUp` -> ~5 s auto-return -> restart `level_7`.
  - `level7_exit_restart`: `level_7` (`turn_limit=1`, `save_init="level_6"`) finite miss
    (`±20*x`) -> turn-limit exhaustion `EndGamePopUp` -> manual `exit_play` click -> restart `level_7`.
  - `level1_multiturn_auto`: `level_1` (`turn_limit=5`, `save_init="level_0"`) 5 misses
    (`sqrt(x)`) -> `TimerLabel` countdown `5..0` -> `EndGamePopUp` -> auto-return -> restart `level_1`.
  - `level0_hit_win_auto_restart`: `level_0` (`turn_limit=None`, fresh no-save start)
    target-hitting slope policy (`%.7f*x` from live soldier/target coordinates)
    -> hit target -> `EndGamePopUp` victory -> auto-return -> `campaign.save="level_0"` &
    `level_1` unlock -> restart `level_0`.

Because campaign levels randomize spawn coordinates per run, each row records `raw_observations`
(per-side initial entity coordinates, submitted expressions, raw offset labels, and raw timings)
separately from normalized flow comparison fields, classifies `input_parity` via
`classify_input_parity()`, and prints/records verified `artifact_identity` separately from
scenario results. For strictly identical fixed-input comparisons, see `dual_end_room_truth.py`.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
RE_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from build_client import stage_views  # noqa: E402
from extract_assets import prepare_assets  # noqa: E402

GAME_DIR = REPO_ROOT / '.reference/game'
GODOT_BIN = REPO_ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'
ORIG_SO_SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
PCK_SHA256 = '24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a'
OUT = RE_ROOT / 'fixtures/dual_end_pilot_truth.jsonl'
WORK_BASE = REPO_ROOT / '.agent-work/dual-end-pilot'

EXPECTED_PLAYER_BUILD_EXPORTS = frozenset({
    '__cxa_thread_atexit_impl',
    'gdext_rust_init',
})
PLAYER_BUILD_PLATFORM = 'linux-x86_64-elf64-dyn'
COMPARISON_MODE_SAME_POLICY = 'same_policy_flow'
INPUT_PARITY_IDENTICAL = 'identical_fixed_input'
INPUT_PARITY_DIVERGENT = 'same_policy_divergent_inputs'


class PlayerBuildIdentityError(RuntimeError):
    """Raised when a candidate rebuilt .so is not a valid Linux x86-64 player-build."""


class NetworkIsolationError(RuntimeError):
    """Raised when the active network namespace exposes non-loopback interfaces."""


class FixedInputMismatchError(ValueError):
    """Raised when a fixed-input comparison receives divergent inputs across sides."""

STAGE_ORDER = (
    'boot',
    'campaign_open',
    'level_start',
    'play_turns',
    'endgame_popup',
    'render_popup',
    'return_timing',
    'after_return',
    'restart',
)

SCENARIOS = [
    (
        'level7_auto_restart',
        {
            'save_init': 'level_6',
            'level': 'level_7',
            'next_level': 'level_8',
            'turns': 1,
            'mode': 'sqrt_dud',
            'exit_mode': 'auto',
            'do_restart': True,
        },
    ),
    (
        'level7_exit_restart',
        {
            'save_init': 'level_6',
            'level': 'level_7',
            'next_level': 'level_8',
            'turns': 1,
            'mode': 'steep_miss',
            'exit_mode': 'manual_exit',
            'do_restart': True,
        },
    ),
    (
        'level1_multiturn_auto',
        {
            'save_init': 'level_0',
            'level': 'level_1',
            'next_level': 'level_2',
            'turns': 5,
            'mode': 'sqrt_dud',
            'exit_mode': 'auto',
            'do_restart': True,
        },
    ),
    (
        'level0_hit_win_auto_restart',
        {
            'save_init': None,
            'level': 'level_0',
            'next_level': 'level_1',
            'turns': 1,
            'mode': 'hit_slope',
            'exit_mode': 'auto',
            'do_restart': True,
        },
    ),
]

OFFSET_FINITE_RE = re.compile(r'^ [+-] \d+(?:\.\d+)?(?:e[+-]?\d+)? $')

GD_SCRIPT = r'''extends SceneTree
const SAVE := "user://campaign.save"
var node
var play
var popup
var campaign
var cfg

func _initialize():
    run.call_deferred()

func press(parent, cmd):
    for b in parent.find_children("*", "GraphwarButton", true, false):
        if b.get("input_text") == cmd:
            b.emit_signal("pressed")
            return true
    push_error("missing button " + cmd)
    return false

func read_save():
    if FileAccess.file_exists(SAVE):
        return FileAccess.get_file_as_string(SAVE)
    return null

func entity_positions():
    var board = play.find_child("GraphwarPlane", true, false)
    var positions = []
    if board == null:
        return positions
    for spr in board.find_children("*", "Sprite2D", true, false):
        if spr.visible and spr.get_parent().is_class("EntityDrawer") and not positions.has(spr.position):
            positions.append(spr.position)
    return positions

func compute_target_slope():
    var positions = entity_positions()
    if positions.size() != 2:
        return {"ok": false, "count": positions.size(), "slope": null}
    var delta: Vector2 = positions[1] - positions[0]
    if abs(delta.x) <= 0.0:
        return {"ok": false, "count": positions.size(), "slope": null}
    return {"ok": true, "count": positions.size(), "slope": -delta.y / delta.x}

func dump_popup(next_level):
    var info = {
        "popup_visible": popup.visible,
        "popup_visible_in_tree": popup.is_visible_in_tree(),
        "play_visible": play.visible,
        "campaign_visible": campaign.visible,
        "labels": [],
        "rich_labels": [],
        "buttons": [],
        "slots": [],
    }
    var timer_lbl = play.find_child("TimerLabel", true, false)
    info["timer_label"] = timer_lbl.text if timer_lbl else null
    var offset_lbl = play.find_child("OffsetLabel", true, false)
    info["offset_label"] = offset_lbl.text if offset_lbl else null
    info["save_during_popup"] = read_save()
    var next_btn = campaign.find_child(next_level, true, false)
    info["next_level_visible_during_popup"] = next_btn.visible if next_btn else null
    for lbl in popup.find_children("*", "Label", true, false):
        info["labels"].append({
            "path": str(popup.get_path_to(lbl)),
            "name": lbl.name,
            "visible": lbl.visible,
            "visible_in_tree": lbl.is_visible_in_tree(),
            "text": lbl.text,
            "rect": [lbl.global_position.x, lbl.global_position.y, lbl.size.x, lbl.size.y],
        })
    for rlbl in popup.find_children("*", "RichTextLabel", true, false):
        info["rich_labels"].append({
            "path": str(popup.get_path_to(rlbl)),
            "name": rlbl.name,
            "visible": rlbl.visible,
            "text": rlbl.text,
        })
    for btn in popup.find_children("*", "BaseButton", true, false):
        info["buttons"].append({
            "path": str(popup.get_path_to(btn)),
            "name": btn.name,
            "class": btn.get_class(),
            "visible": btn.visible,
            "visible_in_tree": btn.is_visible_in_tree(),
            "disabled": btn.disabled,
            "text": btn.text,
            "input_text": btn.get("input_text") if btn.is_class("GraphwarButton") else null,
            "long_press_text": btn.get("long_press_text") if btn.is_class("GraphwarButton") else null,
            "icon": btn.icon.resource_path if btn.icon else null,
            "icon_loaded": btn.icon != null,
            "rect": [btn.global_position.x, btn.global_position.y, btn.size.x, btn.size.y],
        })
    for i in range(1, 11):
        var c = popup.find_child("VictoryPlayerContainer%d" % i, true, false)
        if c:
            var skin = c.find_child("SkinIcon", true, false)
            var face = c.find_child("FaceIcon", true, false)
            var hat = c.find_child("HatIcon", true, false)
            info["slots"].append({
                "slot": i,
                "visible": c.visible,
                "skin": skin.texture.resource_path if (skin and skin.texture) else null,
                "skin_loaded": (skin != null and skin.texture != null),
                "face": face.texture.resource_path if (face and face.texture) else null,
                "face_loaded": (face != null and face.texture != null),
                "hat": hat.texture.resource_path if (hat and hat.texture) else null,
                "hat_loaded": (hat != null and hat.texture != null),
            })
    var panel = popup.find_child("Panel", true, false)
    if panel:
        info["panel_rect"] = [panel.global_position.x, panel.global_position.y, panel.size.x, panel.size.y]
    else:
        info["panel_rect"] = null
    return info

func inspect_rendered_popup(png_path):
    await RenderingServer.frame_post_draw
    var img = root.get_texture().get_image()
    if png_path != "":
        img.save_png(png_path)
    var panel = popup.find_child("Panel", true, false)
    if panel == null:
        return {
            "viewport": [img.get_width(), img.get_height()],
            "inner_crop_rect": null,
            "inner_crop_rgba_sha256": null,
            "red_samples": 0,
            "blue_samples": 0,
            "white_samples": 0,
            "green_bg_samples": 0,
            "yellow_samples": 0,
        }
    var px := int(panel.global_position.x) + 12
    var py := int(panel.global_position.y) + 12
    var pw := int(panel.size.x) - 24
    var ph := int(panel.size.y) - 24
    var inner = img.get_region(Rect2i(px, py, pw, ph))
    inner.convert(Image.FORMAT_RGBA8)
    var raw = inner.get_data()
    var ctx = HashingContext.new()
    ctx.start(HashingContext.HASH_SHA256)
    ctx.update(raw)
    var inner_sha = ctx.finish().hex_encode()
    var red_px := 0
    var blue_px := 0
    var white_px := 0
    var green_bg_px := 0
    var yellow_px := 0
    for y in range(0, ph, 2):
        for x in range(0, pw, 2):
            var c = inner.get_pixel(x, y)
            if c.r > 0.8 and c.g < 0.2 and c.b < 0.2:
                red_px += 1
            elif c.b > 0.8 and c.r < 0.2 and c.g < 0.2:
                blue_px += 1
            elif c.r > 0.8 and c.g > 0.7 and c.b < 0.3:
                yellow_px += 1
            elif c.r > 0.9 and c.g > 0.9 and c.b > 0.9:
                white_px += 1
            elif c.g > c.r and c.g > c.b and c.g > 0.1 and c.g < 0.3:
                green_bg_px += 1
    return {
        "viewport": [img.get_width(), img.get_height()],
        "inner_crop_rect": [px, py, pw, ph],
        "inner_crop_rgba_sha256": inner_sha,
        "red_samples": red_px,
        "blue_samples": blue_px,
        "white_samples": white_px,
        "green_bg_samples": green_bg_px,
        "yellow_samples": yellow_px,
    }

func submit_expr(field, expr):
    field.text = expr
    field.emit_signal("text_changed", field.text)
    for i in 4:
        await process_frame
    field.emit_signal("text_submitted", field.text)

func run():
    cfg = JSON.parse_string(OS.get_environment("PILOT_CFG"))
    var save_init = cfg["save_init"]
    var level = cfg["level"]
    var next_level = cfg["next_level"]
    var turns = int(cfg["turns"])
    var mode = cfg["mode"]
    var exit_mode = cfg["exit_mode"]
    var png_path = cfg["png_path"]

    if save_init != null:
        var f = FileAccess.open(SAVE, FileAccess.WRITE)
        f.store_string(save_init)
        f.close()

    var scene_path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
    node = load(scene_path).instantiate()
    root.add_child(node)
    play = node.find_child("PlayScreen", true, false)
    popup = node.find_child("EndGamePopUp", true, false)
    campaign = node.find_child("Campaign", true, false)
    for i in 8:
        await process_frame

    var boot_info = {
        "display_server": DisplayServer.get_name(),
        "play_visible": play.visible,
        "popup_visible": popup.visible,
        "campaign_visible": campaign.visible,
    }

    press(node, "campaign")
    for i in 240:
        await process_frame
        if i >= 6 and campaign.visible:
            break
    var lvl_btn = campaign.find_child(level, true, false)
    var next_btn = campaign.find_child(next_level, true, false)
    var campaign_open_info = {
        "campaign_visible": campaign.visible,
        "play_visible": play.visible,
        "popup_visible": popup.visible,
        "level_visible": lvl_btn.visible if lvl_btn else null,
        "next_level_visible": next_btn.visible if next_btn else null,
        "save_before": read_save(),
    }

    for key in [level, "start_level"]:
        press(node, key)
        for i in 240:
            await process_frame
            if i >= 6 and (key != "start_level" or play.visible):
                break
    for i in 75:
        await process_frame

    var field = play.find_child("GraphwarFunctionInput", true, false)
    var timer_lbl = play.find_child("TimerLabel", true, false)
    var offset_lbl = play.find_child("OffsetLabel", true, false)
    var initial_entities = entity_positions()
    var initial_entity_coords = []
    for pos in initial_entities:
        initial_entity_coords.append([pos.x, pos.y])
    var level_start_info = {
        "play_visible": play.visible,
        "popup_visible": popup.visible,
        "campaign_visible": campaign.visible,
        "timer_label": timer_lbl.text if timer_lbl else null,
        "timer_visible": timer_lbl.is_visible_in_tree() if timer_lbl else null,
        "input_text": field.text,
        "input_editable": field.editable,
        "input_is_editing": field.is_editing(),
        "input_has_focus": field.has_focus(),
        "entity_count": initial_entities.size(),
    }

    var timer_seq = [timer_lbl.text if timer_lbl else null]
    var submitted_expressions = []
    var last_expr = ""
    var slope_error = null
    var turns_completed := 0
    var frames_to_popup := -1
    var t_submit_ms := 0
    var t_popup_ms := 0

    for t in range(turns):
        var expr = "sqrt(x)"
        if mode == "steep_miss" or mode == "hit_slope":
            var s = compute_target_slope()
            if not s["ok"]:
                slope_error = "entity_count=%d" % int(s["count"])
                break
            var slope = float(s["slope"])
            if mode == "steep_miss":
                expr = "-20*x" if slope >= 0.0 else "20*x"
            else:
                expr = "%.7f*x" % slope
        last_expr = expr
        submitted_expressions.append(expr)
        t_submit_ms = Time.get_ticks_msec()
        await submit_expr(field, expr)
        turns_completed += 1
        if t < turns - 1:
            var prev_timer = timer_lbl.text if timer_lbl else null
            for i in 600:
                await process_frame
                if (timer_lbl and timer_lbl.text != prev_timer) and field.editable:
                    break
            for i in 6:
                await process_frame
            timer_seq.append(timer_lbl.text if timer_lbl else null)
        else:
            for i in 600:
                await process_frame
                if popup.visible:
                    frames_to_popup = i + 1
                    break
            t_popup_ms = Time.get_ticks_msec()
            for i in 6:
                await process_frame
            timer_seq.append(timer_lbl.text if timer_lbl else null)

    var play_turns_info = {
        "timer_sequence": timer_seq,
        "turns_completed": turns_completed,
        "slope_error": slope_error,
        "popup_appeared": frames_to_popup > 0,
    }

    var popup_info = dump_popup(next_level)
    var offset_before_return = offset_lbl.text if offset_lbl else null
    var render_info = await inspect_rendered_popup(png_path)

    if exit_mode == "manual_exit" and popup.visible:
        press(popup, "exit_play")
    var t_exit_start_ms := Time.get_ticks_msec()
    var frames_to_campaign := -1
    for i in 800:
        await process_frame
        if campaign.visible and not play.visible:
            frames_to_campaign = i + 1
            break
    var t_campaign_ms := Time.get_ticks_msec()
    var ms_from_submit := t_campaign_ms - t_submit_ms
    var ms_to_campaign := t_campaign_ms - (t_exit_start_ms if exit_mode == "manual_exit" else t_popup_ms)

    for i in 6:
        await process_frame
    var after_return_info = {
        "play_visible": play.visible,
        "popup_visible": popup.visible,
        "campaign_visible": campaign.visible,
        "save_after": read_save(),
        "next_level_visible": next_btn.visible if next_btn else null,
    }

    var restart_info = null
    if cfg["do_restart"] and campaign.visible:
        var saw_disabled := false
        for key in [level, "start_level"]:
            press(node, key)
            for i in 240:
                await process_frame
                if not play.visible and not field.editable:
                    saw_disabled = true
                if i >= 6 and (key != "start_level" or play.visible):
                    break
        for i in 75:
            await process_frame
        restart_info = {
            "play_visible": play.visible,
            "popup_visible": popup.visible,
            "campaign_visible": campaign.visible,
            "timer_label": timer_lbl.text if timer_lbl else null,
            "input_retained": field.text == last_expr,
            "input_empty": field.text == "",
            "input_editable": field.editable,
            "input_is_editing": field.is_editing(),
            "input_has_focus": field.has_focus(),
            "saw_disabled_before_play": saw_disabled,
            "offset_label_unchanged": (offset_lbl.text == offset_before_return) if offset_lbl else null,
        }

    var result = {
        "stages": {
            "boot": boot_info,
            "campaign_open": campaign_open_info,
            "level_start": level_start_info,
            "play_turns": play_turns_info,
            "endgame_popup": popup_info,
            "render_popup": render_info,
            "after_return": after_return_info,
            "restart": restart_info,
        },
        "timing": {
            "frames_to_popup": frames_to_popup,
            "frames_to_campaign": frames_to_campaign,
            "ms_from_submit": ms_from_submit,
            "ms_to_campaign": ms_to_campaign,
        },
        "raw_observations": {
            "initial_entities": initial_entity_coords,
            "submitted_expressions": submitted_expressions,
            "raw_offset_label": offset_before_return,
        },
    }
    print("PILOT_RESULT ", JSON.stringify(result))
    node.queue_free()
    for i in 5:
        await process_frame
    print("DONE")
    quit()
'''


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def format_so_label(so_path: Path) -> str:
    resolved = so_path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return resolved.name


def verify_loopback_only_net(if_nameindex_fn=socket.if_nameindex) -> list[str]:
    ifaces = sorted({name for _, name in if_nameindex_fn()})
    if set(ifaces) != {'lo'}:
        raise NetworkIsolationError(
            f'Loopback-only network namespace required (observed interfaces: {ifaces}).\n'
            'Re-run inside a private loopback-only network namespace:\n'
            "  unshare --user --map-root-user --net bash -ec 'ip link set lo up; "
            ".reference/venv/bin/python re/tools/dual_end_pilot.py ...'"
        )
    return ifaces


def build_cargo_env(target_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env['CARGO_TARGET_DIR'] = str(target_dir)
    if not env.get('CARGO_HOME'):
        cargo_home = REPO_ROOT / '.reference/cargo-home'
        if cargo_home.is_dir():
            env['CARGO_HOME'] = str(cargo_home)
    if not env.get('RUSTUP_HOME'):
        rustup_home = REPO_ROOT / '.reference/rustup'
        if rustup_home.is_dir():
            env['RUSTUP_HOME'] = str(rustup_home)
    toolchain_bin = (
        REPO_ROOT
        / '.reference/rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin'
    )
    if toolchain_bin.is_dir():
        path = env.get('PATH', '')
        parts = path.split(os.pathsep) if path else []
        if str(toolchain_bin) not in parts:
            env['PATH'] = os.pathsep.join([str(toolchain_bin), *parts])
    return env


def verify_elf64_x86_64_shared_object(so_path: Path, sha256_hex: str | None = None) -> None:
    try:
        with so_path.open('rb') as fh:
            hdr = fh.read(20)
    except OSError as exc:
        raise PlayerBuildIdentityError(
            f'cannot read shared object {so_path}: {exc}'
        ) from exc
    sha_note = f' (sha256={sha256_hex})' if sha256_hex else ''
    if len(hdr) < 20 or hdr[:4] != b'\x7fELF':
        raise PlayerBuildIdentityError(
            f'not an ELF binary: {so_path}{sha_note} (magic={hdr[:4]!r})'
        )
    ei_class = hdr[4]
    ei_data = hdr[5]
    e_type, e_machine = struct.unpack_from('<HH', hdr, 16)
    if (ei_class, ei_data, e_type, e_machine) != (2, 1, 3, 62):
        raise PlayerBuildIdentityError(
            f'invalid ELF target for Linux x86-64 shared object: {so_path}{sha_note} '
            f'(class={ei_class}, data={ei_data}, type={e_type}, machine={e_machine}; '
            'expected class=2 [ELF64], data=1 [LE], type=3 [ET_DYN], machine=62 [EM_X86_64])'
        )


def parse_nm_defined_exports(nm_output: str) -> set[str]:
    symbols: set[str] = set()
    for raw in nm_output.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[-1]
        if '@' in name:
            name = name.split('@', 1)[0]
        symbols.add(name)
    return symbols


def read_nm_defined_exports(so_path: Path) -> set[str]:
    proc = subprocess.run(
        ['nm', '-D', '--defined-only', str(so_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise PlayerBuildIdentityError(
            f'nm -D --defined-only failed (rc={proc.returncode}) on {so_path}: '
            f'{proc.stderr.strip() or proc.stdout.strip()}'
        )
    return parse_nm_defined_exports(proc.stdout)


def verify_player_build_so(so_path: Path) -> dict:
    p = Path(so_path).resolve()
    if not p.is_file():
        raise PlayerBuildIdentityError(f'rebuilt shared object not found: {p}')
    sha = sha256_file(p)
    verify_elf64_x86_64_shared_object(p, sha256_hex=sha)
    exports = read_nm_defined_exports(p)
    gw2_exports = sorted(s for s in exports if s.startswith('gw2_'))
    extra_exports = sorted(exports - EXPECTED_PLAYER_BUILD_EXPORTS)
    missing_exports = sorted(EXPECTED_PLAYER_BUILD_EXPORTS - exports)
    if exports != EXPECTED_PLAYER_BUILD_EXPORTS:
        details = []
        if gw2_exports:
            details.append(
                f'forbidden dev/research gw2_* exports ({len(gw2_exports)}): {gw2_exports}'
            )
        non_gw2_extra = [s for s in extra_exports if not s.startswith('gw2_')]
        if non_gw2_extra:
            details.append(f'unexpected extra exports: {non_gw2_extra}')
        if missing_exports:
            details.append(f'missing required exports: {missing_exports}')
        raise PlayerBuildIdentityError(
            f'REJECTED non-player-build shared object: {p}\n'
            f'  sha256:   {sha}\n'
            f'  observed: {sorted(exports)}\n'
            f'  expected: {sorted(EXPECTED_PLAYER_BUILD_EXPORTS)}\n'
            f'  reason:   {"; ".join(details)}'
        )
    return {
        'path': str(p),
        'label': format_so_label(p),
        'sha256': sha,
        'platform': PLAYER_BUILD_PLATFORM,
        'defined_exports': sorted(exports),
        'exports_verified': True,
    }


def build_artifact_identity(identity: dict, source: str, strict_rebuilt_sha: bool) -> dict:
    return {
        'rebuilt_so_path': identity['label'],
        'rebuilt_so_sha256': identity['sha256'],
        'rebuilt_so_source': source,
        'platform': identity['platform'],
        'defined_exports': list(identity['defined_exports']),
        'exports_verified': bool(identity['exports_verified']),
        'strict_rebuilt_sha': bool(strict_rebuilt_sha),
    }


def _normalize_coord_value(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return None
    return 0.0 if f == 0.0 else f


def _normalize_entity(ent):
    if isinstance(ent, (list, tuple)) and len(ent) == 2:
        x = _normalize_coord_value(ent[0])
        y = _normalize_coord_value(ent[1])
        if x is None or y is None:
            return None
        return [x, y]
    if isinstance(ent, dict) and ent:
        out = {}
        for k in sorted(ent.keys()):
            v = ent[k]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                nv = _normalize_coord_value(v)
                if nv is None:
                    return None
                out[k] = int(v) if isinstance(v, int) and k.endswith('_id') else nv
            else:
                out[k] = v
        return out
    return None


def _normalize_entities(entities):
    if not isinstance(entities, list) or not entities:
        return None
    norm = []
    for ent in entities:
        item = _normalize_entity(ent)
        if item is None:
            return None
        norm.append(item)
    return norm


def verify_fixed_input_pair(
    orig_raw: dict,
    rebuilt_raw: dict,
    *,
    require_expressions: bool = True,
    raise_on_mismatch: bool = False,
) -> dict:
    """Verify whether original and rebuilt sides ran on identical fixed inputs.

    Rejects (returns ``ok=False`` with explicit ``reasons``, or raises
    ``FixedInputMismatchError`` when ``raise_on_mismatch=True``) whenever initial
    entity coordinates, submitted expressions, or optional scripted room frames
    differ or are missing across sides, regardless of whether normalized flow
    outputs matched.
    """
    reasons: list[str] = []
    if not isinstance(orig_raw, dict) or not isinstance(rebuilt_raw, dict):
        reasons.append('raw observation records must be dicts on both sides')
        orig_entities = None
        rebuilt_entities = None
        orig_exprs = None
        rebuilt_exprs = None
    else:
        orig_entities = orig_raw.get('initial_entities')
        rebuilt_entities = rebuilt_raw.get('initial_entities')
        norm_orig_ent = _normalize_entities(orig_entities)
        norm_rebuilt_ent = _normalize_entities(rebuilt_entities)
        if norm_orig_ent is None or norm_rebuilt_ent is None:
            reasons.append(
                f'missing or malformed initial_entities: orig={orig_entities!r}, '
                f'rebuilt={rebuilt_entities!r}'
            )
        elif norm_orig_ent != norm_rebuilt_ent:
            reasons.append(
                f'initial_entities differ: orig={norm_orig_ent!r} vs rebuilt={norm_rebuilt_ent!r}'
            )

        orig_exprs = orig_raw.get('submitted_expressions')
        rebuilt_exprs = rebuilt_raw.get('submitted_expressions')
        exprs_valid = (
            isinstance(orig_exprs, list)
            and isinstance(rebuilt_exprs, list)
            and all(isinstance(s, str) for s in orig_exprs)
            and all(isinstance(s, str) for s in rebuilt_exprs)
        )
        if not exprs_valid:
            reasons.append(
                f'missing or malformed submitted_expressions: orig={orig_exprs!r}, '
                f'rebuilt={rebuilt_exprs!r}'
            )
        elif require_expressions and (not orig_exprs or not rebuilt_exprs):
            reasons.append(
                f'empty submitted_expressions: orig={orig_exprs!r}, rebuilt={rebuilt_exprs!r}'
            )
        elif orig_exprs != rebuilt_exprs:
            reasons.append(
                f'submitted_expressions differ: orig={orig_exprs!r} vs rebuilt={rebuilt_exprs!r}'
            )

        if 'scripted_frames' in orig_raw or 'scripted_frames' in rebuilt_raw:
            orig_frames = orig_raw.get('scripted_frames')
            rebuilt_frames = rebuilt_raw.get('scripted_frames')
            if not isinstance(orig_frames, list) or not isinstance(rebuilt_frames, list):
                reasons.append('scripted_frames must be lists on both sides when supplied')
            elif orig_frames != rebuilt_frames:
                reasons.append(
                    f'scripted_frames differ (orig={len(orig_frames)} frames vs '
                    f'rebuilt={len(rebuilt_frames)} frames)'
                )

    ok = not reasons
    parity = INPUT_PARITY_IDENTICAL if ok else INPUT_PARITY_DIVERGENT
    if not ok and raise_on_mismatch:
        raise FixedInputMismatchError('; '.join(reasons))
    return {
        'ok': ok,
        'input_parity': parity,
        'reasons': reasons,
        'orig_initial_entities': orig_entities,
        'rebuilt_initial_entities': rebuilt_entities,
        'orig_submitted_expressions': orig_exprs,
        'rebuilt_submitted_expressions': rebuilt_exprs,
    }


def classify_input_parity(
    orig_raw: dict,
    rebuilt_raw: dict,
    *,
    require_expressions: bool = True,
) -> str:
    return verify_fixed_input_pair(
        orig_raw,
        rebuilt_raw,
        require_expressions=require_expressions,
    )['input_parity']


def validate_raw_observations(raw_obs: dict, scenario: str, expected_turns: int | None = None) -> None:
    if not isinstance(raw_obs, dict):
        raise AssertionError(f'{scenario}: raw_observations must be a dict')
    for side in ('orig', 'rebuilt'):
        rec = raw_obs.get(side)
        if not isinstance(rec, dict):
            raise AssertionError(f'{scenario}: raw_observations[{side!r}] missing or not a dict')
        if _normalize_entities(rec.get('initial_entities')) is None:
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].initial_entities missing or empty: '
                f'{rec.get("initial_entities")!r}'
            )
        exprs = rec.get('submitted_expressions')
        if not isinstance(exprs, list) or not exprs or not all(isinstance(x, str) and x for x in exprs):
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].submitted_expressions missing or empty: '
                f'{exprs!r}'
            )
        if expected_turns is not None and len(exprs) != expected_turns:
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].submitted_expressions count '
                f'{len(exprs)} != expected turns {expected_turns}'
            )
        if not isinstance(rec.get('raw_offset_label'), str):
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].raw_offset_label must be str: '
                f'{rec.get("raw_offset_label")!r}'
            )
        timing = rec.get('raw_timing')
        if not isinstance(timing, dict):
            raise AssertionError(f'{scenario}: raw_observations[{side!r}].raw_timing missing')
        for key in ('frames_to_popup', 'frames_to_campaign', 'ms_from_submit', 'ms_to_campaign'):
            val = timing.get(key)
            if isinstance(val, bool) or not isinstance(val, int):
                raise AssertionError(
                    f'{scenario}: raw_observations[{side!r}].raw_timing[{key!r}] invalid: {val!r}'
                )


def verify_original_assets():
    so_path = GAME_DIR / 'libgraphwarrust.so'
    pck_path = GAME_DIR / 'Graphwar.pck'
    if not so_path.is_file():
        raise FileNotFoundError(f'missing original library: {so_path}')
    if not pck_path.is_file():
        raise FileNotFoundError(f'missing original pck: {pck_path}')
    if not GODOT_BIN.is_file():
        raise FileNotFoundError(f'missing Godot binary: {GODOT_BIN}')
    so_hash = sha256_file(so_path)
    pck_hash = sha256_file(pck_path)
    if so_hash != ORIG_SO_SHA256:
        raise RuntimeError(f'libgraphwarrust.so sha256 mismatch: {so_hash}')
    if pck_hash != PCK_SHA256:
        raise RuntimeError(f'Graphwar.pck sha256 mismatch: {pck_hash}')
    return so_hash, pck_hash


def resolve_rebuilt_so(explicit: Path | None, *, no_build: bool = False) -> tuple[Path, str]:
    if explicit is not None:
        p = explicit.resolve()
        if not p.is_file():
            raise FileNotFoundError(f'--rebuilt-so not found: {p}')
        return p, 'explicit_rebuilt_so'

    target_dir_env = os.environ.get('CARGO_TARGET_DIR')
    if no_build:
        candidates = []
        if target_dir_env:
            candidates.append(Path(target_dir_env) / 'release/libgw2_rebuild.so')
        candidates.extend([
            REPO_ROOT / '.agent-work/target/release/libgw2_rebuild.so',
            REPO_ROOT / 'target/release/libgw2_rebuild.so',
        ])
        for cand in candidates:
            if cand.is_file():
                return cand.resolve(), 'reused_no_build'
        raise FileNotFoundError(
            'no existing release libgw2_rebuild.so found with --no-build; '
            'pass --rebuilt-so <path> or omit --no-build to run incremental player-build'
        )

    target_dir = Path(target_dir_env) if target_dir_env else (REPO_ROOT / '.agent-work/target')
    env = build_cargo_env(target_dir)
    cmd = [
        'cargo', 'build', '--frozen', '--release',
        '-p', 'gw2-rebuild', '--lib',
        '--no-default-features', '--features', 'player-build',
    ]
    print('[dual-end] building release player-build:', ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=REPO_ROOT, env=env, check=True)
    built = (target_dir / 'release/libgw2_rebuild.so').resolve()
    if not built.is_file():
        raise FileNotFoundError(f'expected built library missing: {built}')
    return built, 'cargo_player_build'


def stage_original(work: Path) -> Path:
    orig_dir = work / 'orig_game'
    orig_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(GODOT_BIN, orig_dir / 'Graphwar.x86_64')
    shutil.copy2(GAME_DIR / 'Graphwar.pck', orig_dir / 'Graphwar.pck')
    shutil.copy2(GAME_DIR / 'libgraphwarrust.so', orig_dir / 'libgraphwarrust.so')
    return orig_dir


def stage_rebuilt(work: Path, rebuilt_so: Path) -> Path:
    stage = work / 'rebuilt_client'
    stage.mkdir(parents=True, exist_ok=True)
    stage_views(REPO_ROOT / 'client', stage)
    prepare_assets(GAME_DIR / 'Graphwar.pck', stage / 'assets')
    shutil.copyfile(rebuilt_so, stage / 'libgw2_rebuild.so')
    import_home = work / 'home_rebuilt_import'
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    for k, sub in (
        ('HOME', ''),
        ('XDG_DATA_HOME', 'data'),
        ('XDG_CONFIG_HOME', 'config'),
        ('XDG_CACHE_HOME', 'cache'),
    ):
        d = import_home / sub if sub else import_home
        d.mkdir(parents=True, exist_ok=True)
        env[k] = str(d)
    env['GODOT_SILENCE_ROOT_WARNING'] = '1'
    env['GW2_BROKER_ADDR'] = 'off'
    proc = subprocess.run(
        [str(GODOT_BIN), '--headless', '--path', str(stage), '--import'],
        cwd=stage,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f'Godot --import failed (rc={proc.returncode}):\n' + proc.stdout[-2500:])
    return stage


def normalize_offset_label(raw_val, mode: str):
    if mode == 'sqrt_dud':
        return raw_val
    if isinstance(raw_val, str) and OFFSET_FINITE_RE.match(raw_val):
        return '<finite_offset_format>'
    return raw_val


def evaluate_return_timing(timing: dict, exit_mode: str) -> dict:
    f_camp = timing['frames_to_campaign']
    ms_sub = timing['ms_from_submit']
    ms_camp = timing['ms_to_campaign']
    if exit_mode == 'auto':
        ok = (f_camp >= 1) and (4500 <= ms_sub <= 30000) and (0 < ms_camp <= 15000)
    else:
        ok = (1 <= f_camp <= 60) and (0 <= ms_camp <= 3000)
    return {
        'exit_mode': exit_mode,
        'returned_to_campaign': f_camp > 0,
        'timing_window_ok': ok,
    }


def run_side_case(
    side: str,
    side_dir: Path,
    script_path: Path,
    work_dir: Path,
    case_id: str,
    cfg: dict,
    png_dir: Path | None,
):
    home = work_dir / f'home_{side}_{case_id}'
    for d in ('data', 'config', 'cache'):
        (home / d).mkdir(parents=True, exist_ok=True)
    png_path = str(png_dir / f'{case_id}_{side}_popup.png') if png_dir is not None else ''
    cfg_full = dict(cfg, png_path=png_path)
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    env.update({
        'HOME': str(home),
        'USER': 'pilot',
        'USERNAME': 'pilot',
        'XDG_DATA_HOME': str(home / 'data'),
        'XDG_CONFIG_HOME': str(home / 'config'),
        'XDG_CACHE_HOME': str(home / 'cache'),
        'GODOT_SILENCE_ROOT_WARNING': '1',
        'GW2_BROKER_ADDR': 'off',
        'PILOT_CFG': json.dumps(cfg_full),
        '__EGL_VENDOR_LIBRARY_FILENAMES': '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
        'LIBGLX_VENDOR_LIBRARY_NAME': 'mesa',
        'LIBGL_ALWAYS_SOFTWARE': '1',
        'GALLIUM_DRIVER': 'llvmpipe',
    })
    if side == 'original':
        cmd = [
            'xvfb-run', '-a', '-s', '-screen 0 1920x1160x24 -nolisten tcp',
            str(side_dir / 'Graphwar.x86_64'),
            '--main-pack', str(side_dir / 'Graphwar.pck'),
            '--rendering-driver', 'opengl3',
            '--resolution', '1920x1160',
            '--max-fps', '60',
            '--disable-crash-handler',
            '--script', str(script_path),
        ]
    else:
        cmd = [
            'xvfb-run', '-a', '-s', '-screen 0 1920x1160x24 -nolisten tcp',
            str(GODOT_BIN),
            '--path', str(side_dir),
            '--rendering-driver', 'opengl3',
            '--resolution', '1920x1160',
            '--max-fps', '60',
            '--disable-crash-handler',
            '--script', str(script_path),
        ]

    proc = subprocess.run(
        cmd,
        cwd=side_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
    )
    lines = proc.stdout.splitlines()
    result_lines = [l[len('PILOT_RESULT '):] for l in lines if l.startswith('PILOT_RESULT ')]
    if proc.returncode != 0 or 'DONE' not in lines or len(result_lines) != 1:
        raise RuntimeError(
            f'{side}/{case_id} failed (rc={proc.returncode}):\n' + proc.stdout[-3000:]
        )
    raw = json.loads(result_lines[0])
    stages = raw['stages']
    timing = raw['timing']
    raw_from_gd = raw.get('raw_observations') or {}
    raw_offset_label = raw_from_gd.get('raw_offset_label')
    if raw_offset_label is None:
        raw_offset_label = stages['endgame_popup'].get('offset_label')

    raw_obs = {
        'initial_entities': raw_from_gd.get('initial_entities', []),
        'submitted_expressions': raw_from_gd.get('submitted_expressions', []),
        'raw_offset_label': raw_offset_label,
        'raw_timing': timing,
    }

    # Normalize random-y0 OffsetLabel deterministically while preserving format mismatches.
    ep = dict(stages['endgame_popup'])
    ep['offset_label'] = normalize_offset_label(ep.get('offset_label'), cfg['mode'])
    stages['endgame_popup'] = ep
    stages['return_timing'] = evaluate_return_timing(timing, cfg['exit_mode'])

    ordered_stages = {k: stages[k] for k in STAGE_ORDER}
    return ordered_stages, raw_obs


def flatten_fields(obj, prefix=''):
    out = []
    if isinstance(obj, dict):
        for k in sorted(obj.keys()):
            sub = f'{prefix}.{k}' if prefix else k
            out.extend(flatten_fields(obj[k], sub))
    elif isinstance(obj, list):
        if all(not isinstance(x, (dict, list)) for x in obj):
            out.append((prefix, obj))
        else:
            for idx, item in enumerate(obj):
                sub = f'{prefix}[{idx}]'
                out.extend(flatten_fields(item, sub))
    else:
        out.append((prefix, obj))
    return out


def compare_sides(orig_stages: dict, rebuilt_stages: dict):
    matched = []
    divergences = []
    for stage in STAGE_ORDER:
        o_map = dict(flatten_fields(orig_stages[stage]))
        r_map = dict(flatten_fields(rebuilt_stages[stage]))
        all_keys = list(o_map.keys())
        for k in r_map.keys():
            if k not in o_map:
                all_keys.append(k)
        for field in all_keys:
            ov = o_map.get(field, '<MISSING>')
            rv = r_map.get(field, '<MISSING>')
            full_name = f'{stage}.{field}' if field else stage
            if ov == rv:
                matched.append(full_name)
            else:
                divergences.append({
                    'stage': stage,
                    'field': field,
                    'orig_value': ov,
                    'rebuilt_value': rv,
                })
    first_div = divergences[0] if divergences else None
    return matched, divergences, first_div


def collect(
    rebuilt_so_arg: Path | None,
    *,
    no_build: bool = False,
    save_pngs: bool = False,
    scenario_filter: list[str] | None = None,
    strict_rebuilt_sha: bool = False,
):
    net_ifaces = verify_loopback_only_net()
    orig_so_sha, pck_sha = verify_original_assets()
    rebuilt_so, rebuilt_so_source = resolve_rebuilt_so(rebuilt_so_arg, no_build=no_build)
    identity = verify_player_build_so(rebuilt_so)
    rebuilt_so_sha = identity['sha256']
    artifact_identity = build_artifact_identity(
        identity,
        source=rebuilt_so_source,
        strict_rebuilt_sha=strict_rebuilt_sha,
    )

    print(
        '[dual-end] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={rebuilt_so_sha} source={rebuilt_so_source} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'strict_rebuilt_sha={artifact_identity["strict_rebuilt_sha"]} '
        f'net={net_ifaces}',
        flush=True,
    )

    WORK_BASE.mkdir(parents=True, exist_ok=True)
    png_dir = (WORK_BASE / 'pngs') if save_pngs else None
    if png_dir is not None:
        png_dir.mkdir(parents=True, exist_ok=True)

    selected = [
        (cid, cfg) for cid, cfg in SCENARIOS
        if not scenario_filter or cid in scenario_filter
    ]
    if not selected:
        raise ValueError(f'no scenarios matched filter: {scenario_filter}')

    rows = []
    live_timings = {}
    with tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='run-') as tmp:
        work = Path(tmp).resolve()
        orig_dir = stage_original(work)
        rebuilt_dir = stage_rebuilt(work, rebuilt_so)
        script_path = work / 'pilot.gd'
        script_path.write_text(GD_SCRIPT, encoding='utf-8')

        for cid, cfg in selected:
            orig_stages, orig_raw = run_side_case('original', orig_dir, script_path, work, cid, cfg, png_dir)
            rebuilt_stages, rebuilt_raw = run_side_case('rebuilt', rebuilt_dir, script_path, work, cid, cfg, png_dir)
            matched, divergences, first_div = compare_sides(orig_stages, rebuilt_stages)
            input_parity = classify_input_parity(orig_raw, rebuilt_raw)
            raw_observations = {'orig': orig_raw, 'rebuilt': rebuilt_raw}
            validate_raw_observations(raw_observations, cid, expected_turns=int(cfg['turns']))
            orig_t = orig_raw['raw_timing']
            rebuilt_t = rebuilt_raw['raw_timing']
            live_timings[cid] = {'original': orig_t, 'rebuilt': rebuilt_t}
            row = {
                'scenario': cid,
                'comparison_mode': COMPARISON_MODE_SAME_POLICY,
                'input_parity': input_parity,
                'artifact_identity': dict(artifact_identity),
                'viewport': [1920, 1160],
                'renderer': 'opengl3',
                'orig_so_sha256': orig_so_sha,
                'pck_sha256': pck_sha,
                'rebuilt_so_sha256': rebuilt_so_sha,
                'config': cfg,
                'original': orig_stages,
                'rebuilt': rebuilt_stages,
                'raw_observations': raw_observations,
                'matched_count': len(matched),
                'divergence_count': len(divergences),
                'matched_fields': matched,
                'divergences': divergences,
                'first_divergence': first_div,
            }
            rows.append(row)
            status = 'EXACT_MATCH' if not divergences else f'DIVERGED({len(divergences)})'
            fd_desc = (
                'none'
                if first_div is None
                else f"{first_div['stage']}.{first_div['field']} orig={first_div['orig_value']!r} rebuilt={first_div['rebuilt_value']!r}"
            )
            print(
                f'[dual-end] {cid}: mode={COMPARISON_MODE_SAME_POLICY} '
                f'input_parity={input_parity} flow={status} matched={len(matched)} '
                f'orig_panel={str(orig_stages["render_popup"]["inner_crop_rgba_sha256"])[:12]} '
                f'rebuilt_panel={str(rebuilt_stages["render_popup"]["inner_crop_rgba_sha256"])[:12]} '
                f'first_divergence={fd_desc}',
                flush=True,
            )
            print(
                f'[dual-end]   raw orig:    exprs={orig_raw["submitted_expressions"]} '
                f'offset={orig_raw["raw_offset_label"]!r} '
                f'entities={orig_raw["initial_entities"]} timing={orig_t}',
                flush=True,
            )
            print(
                f'[dual-end]   raw rebuilt: exprs={rebuilt_raw["submitted_expressions"]} '
                f'offset={rebuilt_raw["raw_offset_label"]!r} '
                f'entities={rebuilt_raw["initial_entities"]} timing={rebuilt_t}',
                flush=True,
            )
    meta = {
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'rebuilt_so_sha256': rebuilt_so_sha,
        'rebuilt_so_path': str(rebuilt_so),
        'rebuilt_so_source': rebuilt_so_source,
        'artifact_identity': dict(artifact_identity),
        'net_interfaces': net_ifaces,
        'timings': live_timings,
    }
    return rows, meta


def strip_nondeterministic(row: dict) -> dict:
    r = dict(row)
    r.pop('rebuilt_so_sha256', None)
    r.pop('raw_observations', None)
    if isinstance(r.get('artifact_identity'), dict):
        ai = r['artifact_identity']
        r['artifact_identity'] = {
            'platform': ai.get('platform'),
            'defined_exports': ai.get('defined_exports'),
            'exports_verified': ai.get('exports_verified'),
        }
    return r


def strip_rebuilt_sha(row: dict) -> dict:
    return strip_nondeterministic(row)


def dump_jsonl(rows: list[dict]) -> str:
    return ''.join(json.dumps(r, sort_keys=True, separators=(',', ':')) + '\n' for r in rows)


def check_fixture(rows: list[dict], strict_rebuilt_sha: bool, fixture_path: Path = OUT) -> None:
    if not fixture_path.is_file():
        raise FileNotFoundError(f'truth fixture missing: {fixture_path}')
    expected = [
        json.loads(line)
        for line in fixture_path.read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    if len(expected) != len(rows):
        raise AssertionError(f'row count mismatch: expected {len(expected)}, got {len(rows)}')
    legacy_schema = False
    for idx, (exp, got) in enumerate(zip(expected, rows)):
        if got['orig_so_sha256'] != ORIG_SO_SHA256:
            raise AssertionError(f'row {idx}: got orig_so_sha256 mismatch: {got["orig_so_sha256"]}')
        if got['pck_sha256'] != PCK_SHA256:
            raise AssertionError(f'row {idx}: got pck_sha256 mismatch: {got["pck_sha256"]}')
        if exp['orig_so_sha256'] != ORIG_SO_SHA256:
            raise AssertionError(f'row {idx}: fixture orig_so_sha256 mismatch: {exp["orig_so_sha256"]}')
        if exp['pck_sha256'] != PCK_SHA256:
            raise AssertionError(f'row {idx}: fixture pck_sha256 mismatch: {exp["pck_sha256"]}')
        if len(got['rebuilt_so_sha256']) != 64:
            raise AssertionError(f'row {idx}: invalid rebuilt_so_sha256: {got["rebuilt_so_sha256"]!r}')
        ai = got.get('artifact_identity')
        if (
            not isinstance(ai, dict)
            or ai.get('exports_verified') is not True
            or ai.get('platform') != PLAYER_BUILD_PLATFORM
            or set(ai.get('defined_exports') or []) != EXPECTED_PLAYER_BUILD_EXPORTS
            or ai.get('rebuilt_so_sha256') != got['rebuilt_so_sha256']
        ):
            raise AssertionError(f'row {idx} ({got["scenario"]}): invalid artifact_identity: {ai!r}')
        validate_raw_observations(
            got.get('raw_observations'),
            got['scenario'],
            expected_turns=int(got['config']['turns']),
        )
        expected_parity = classify_input_parity(
            got['raw_observations']['orig'],
            got['raw_observations']['rebuilt'],
        )
        if got.get('input_parity') != expected_parity:
            raise AssertionError(
                f"row {idx} ({got['scenario']}) input_parity inconsistent: "
                f"got {got.get('input_parity')!r}, computed {expected_parity!r}"
            )
        if strict_rebuilt_sha and got['rebuilt_so_sha256'] != exp['rebuilt_so_sha256']:
            raise AssertionError(
                f"row {idx} ({got['scenario']}) rebuilt_so_sha256 mismatch: "
                f"expected {exp['rebuilt_so_sha256']}, got {got['rebuilt_so_sha256']}"
            )
        exp_cmp = strip_nondeterministic(exp)
        got_cmp = strip_nondeterministic(got)
        if 'comparison_mode' not in exp_cmp:
            legacy_schema = True
            for k in ('comparison_mode', 'input_parity', 'artifact_identity'):
                got_cmp.pop(k, None)
        if exp_cmp != got_cmp:
            for k in sorted(set(exp_cmp) | set(got_cmp)):
                if exp_cmp.get(k) != got_cmp.get(k):
                    raise AssertionError(
                        f"row {idx} ({got['scenario']}) mismatch on key {k!r}:\n"
                        f"  expected: {json.dumps(exp_cmp.get(k), sort_keys=True)[:1200]}\n"
                        f"  got:      {json.dumps(got_cmp.get(k), sort_keys=True)[:1200]}"
                    )
            raise AssertionError(f"row {idx} ({got['scenario']}) mismatch")
    rebuilt_sha_match = all(e['rebuilt_so_sha256'] == g['rebuilt_so_sha256'] for e, g in zip(expected, rows))
    if legacy_schema:
        print(
            f'[dual-end] NOTE: fixture {fixture_path.name} uses pre-Wave-I schema '
            '(missing comparison_mode/input_parity/artifact_identity); run --write to upgrade',
            flush=True,
        )
    print(
        f'[dual-end] CHECK PASS ({len(rows)} scenarios verified live against {fixture_path.name}; '
        f'rebuilt_so_sha256_exact={rebuilt_sha_match})',
        flush=True,
    )


def parse_scenario_filter(raw_items: list[str] | None) -> list[str] | None:
    if not raw_items:
        return None
    out: list[str] = []
    for item in raw_items:
        for part in item.split(','):
            name = part.strip()
            if name:
                out.append(name)
    return out or None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        '--run',
        action='store_true',
        help='Run both original and rebuilt player-build live and print parity/first-divergence report',
    )
    mode.add_argument(
        '--write',
        action='store_true',
        help='Run both sides live and write truth fixture JSONL (default: re/fixtures/dual_end_pilot_truth.jsonl)',
    )
    mode.add_argument(
        '--check',
        action='store_true',
        help='Run both sides live and verify deterministic flow records against the truth fixture JSONL',
    )
    parser.add_argument(
        '--rebuilt-so',
        type=Path,
        default=None,
        help='Path to a specific rebuilt player-build libgw2_rebuild.so (validated via ELF + nm -D before use)',
    )
    parser.add_argument(
        '--build',
        action='store_true',
        help='Build release player-build incrementally before running (default unless --no-build or --rebuilt-so is set)',
    )
    parser.add_argument(
        '--no-build',
        action='store_true',
        help='Reuse an existing release libgw2_rebuild.so without running cargo build (still validated via ELF + nm -D)',
    )
    parser.add_argument(
        '--save-pngs',
        '--keep-pngs',
        dest='save_pngs',
        action='store_true',
        help='Save popup PNG captures under .agent-work/dual-end-pilot/pngs/',
    )
    parser.add_argument(
        '--scenario',
        '--scenarios',
        dest='scenarios',
        action='append',
        default=None,
        help='Only run named scenario(s) (comma-separated or repeated; only valid with --run)',
    )
    parser.add_argument(
        '--strict-rebuilt-sha',
        action='store_true',
        help='Also require rebuilt_so_sha256 to match fixture byte-for-byte in --check',
    )
    parser.add_argument(
        '--out',
        type=Path,
        default=OUT,
        help='Path to truth fixture JSONL for --write / --check (default: re/fixtures/dual_end_pilot_truth.jsonl)',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    scenario_filter = parse_scenario_filter(args.scenarios)
    if scenario_filter and not args.run:
        parser.error('--scenario/--scenarios is only allowed with --run')
    if args.build and args.no_build:
        parser.error('--build cannot be combined with --no-build')
    if args.build and args.rebuilt_so is not None:
        parser.error('--build cannot be combined with --rebuilt-so')

    try:
        rows, meta = collect(
            rebuilt_so_arg=args.rebuilt_so,
            no_build=args.no_build,
            save_pngs=args.save_pngs,
            scenario_filter=scenario_filter,
            strict_rebuilt_sha=args.strict_rebuilt_sha,
        )
    except (PlayerBuildIdentityError, NetworkIsolationError, FileNotFoundError) as exc:
        print(f'[dual-end] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    ai = meta['artifact_identity']
    print(
        f'[dual-end] SUMMARY orig_so={meta["orig_so_sha256"]} pck={meta["pck_sha256"]} '
        f'rebuilt_so={meta["rebuilt_so_sha256"]} source={ai["rebuilt_so_source"]} '
        f'path={meta["rebuilt_so_path"]} exports_verified={ai["exports_verified"]} '
        f'net={meta["net_interfaces"]}',
        flush=True,
    )

    out_path = args.out
    if args.write:
        text = dump_jsonl(rows)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding='utf-8')
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        print(f'[dual-end] wrote {out_path} ({len(rows)} rows, sha256={digest})', flush=True)
    elif args.check:
        try:
            check_fixture(rows, strict_rebuilt_sha=args.strict_rebuilt_sha, fixture_path=out_path)
        except (AssertionError, FileNotFoundError) as exc:
            print(f'[dual-end] CHECK FAIL: {exc}', file=sys.stderr, flush=True)
            return 1
    else:
        for row in rows:
            print(
                f"\n=== {row['scenario']} (mode={row['comparison_mode']}, "
                f"input_parity={row['input_parity']}, "
                f"matched={row['matched_count']}, divergences={row['divergence_count']}) ==="
            )
            if row['divergences']:
                for d in row['divergences']:
                    print(f"  - {d['stage']}.{d['field']}: orig={d['orig_value']!r} | rebuilt={d['rebuilt_value']!r}")
            else:
                print('  (zero divergences)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
