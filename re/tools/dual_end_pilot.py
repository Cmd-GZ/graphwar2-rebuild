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
from client_assets import stage_sounds, verify_sounds  # noqa: E402
from extract_assets import prepare_assets  # noqa: E402
from ref_paths import resolve_reference_dir  # noqa: E402
from xvfb_screen import screen_args  # noqa: E402

REF_DIR = resolve_reference_dir(REPO_ROOT)
GAME_DIR = REF_DIR / 'game'
GODOT_BIN = REF_DIR / 'godot/Godot_v4.7.2-stable_linux.x86_64'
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
REQUIRED_LINUX_X86_64_GDEXT_KEYS = (
    'linux.debug.x86_64',
    'linux.release.x86_64',
)
NON_LINUX_X86_64_GDEXT_TAGS = frozenset({
    'windows', 'win32', 'win64',
    'macos', 'osx',
    'android', 'ios', 'visionos',
    'web', 'javascript', 'wasm32',
    'uwp',
    'bsd', 'freebsd', 'netbsd', 'openbsd',
    'arm32', 'arm64', 'armv7', 'armv8',
    'x86_32', 'x86', '32',
    'riscv64', 'ppc32', 'ppc64', 's390x', 'loongarch64',
})
ROOM_ENTITY_REQUIRED_KEYS = ('entity_id', 'pos_x', 'pos_y', 'radius')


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

func inspect_runtime_library():
    var mapped_exec_paths = []
    var seen = {}
    var maps_readable = false
    var f = FileAccess.open("/proc/self/maps", FileAccess.READ)
    if f != null:
        maps_readable = true
        var exe_path = OS.get_executable_path()
        while not f.eof_reached():
            var line = f.get_line()
            if line == "":
                continue
            var sp1 = line.find(" ")
            if sp1 <= 0:
                continue
            var sp2 = line.find(" ", sp1 + 1)
            if sp2 <= sp1 + 1:
                continue
            var perms = line.substr(sp1 + 1, sp2 - sp1 - 1)
            if not perms.contains("x"):
                continue
            var slash = line.find("/", sp2 + 1)
            if slash < 0:
                continue
            var path = line.substr(slash).strip_edges()
            if path == exe_path:
                continue
            if path.begins_with("/usr/") or path.begins_with("/lib/") or path.begins_with("/lib64/"):
                continue
            if not seen.has(path):
                seen[path] = true
                mapped_exec_paths.append(path)
        f.close()
    mapped_exec_paths.sort()
    return {
        "has_graphwar_root_node": ClassDB.class_exists("GraphwarRootNode"),
        "has_dev_diagnostics": ClassDB.class_has_method("GraphwarRootNode", "live_state_snapshot"),
        "maps_readable": maps_readable,
        "mapped_exec_paths": mapped_exec_paths,
    }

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
    var runtime_probe = inspect_runtime_library()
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
        "runtime_probe": runtime_probe,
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
        cargo_home = REF_DIR / 'cargo-home'
        if cargo_home.is_dir():
            env['CARGO_HOME'] = str(cargo_home)
    if not env.get('RUSTUP_HOME'):
        rustup_home = REF_DIR / 'rustup'
        if rustup_home.is_dir():
            env['RUSTUP_HOME'] = str(rustup_home)
    toolchain_bin = (
        REF_DIR
        / 'rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin'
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


def _is_sha256_hex(val) -> bool:
    return (
        isinstance(val, str)
        and len(val) == 64
        and all(ch in '0123456789abcdef' for ch in val)
    )


def verify_player_build_so(so_path: Path, *, allow_original_sha: bool = False) -> dict:
    p = Path(so_path).resolve()
    if not p.is_file():
        raise PlayerBuildIdentityError(f'rebuilt shared object not found: {p}')
    sha = sha256_file(p)
    if not allow_original_sha and sha == ORIG_SO_SHA256:
        raise PlayerBuildIdentityError(
            f'REJECTED original Linux 2.0.60 binary passed as rebuilt player-build: {p}\n'
            f'  sha256: {sha}\n'
            '  reason: sha256 matches known original libgraphwarrust.so (ORIG_SO_SHA256); '
            'identical dynamic ABI exports alone do not prove rebuilt provenance'
        )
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


def verify_player_build_abi(so_path: Path) -> dict:
    """Verify ELF64 x86-64 player-build dynamic ABI without rejecting ORIG_SO_SHA256.

    Intended strictly for positive ABI controls against the reference original
    `libgraphwarrust.so`. Rebuilt artifact gates must call `verify_player_build_so`.
    """
    return verify_player_build_so(so_path, allow_original_sha=True)


def _parse_godot_config_sections(path: Path, *, label: str) -> dict[str, dict[str, str]]:
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise PlayerBuildIdentityError(f'cannot read {label} ({path}): {exc}') from exc
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith(';') or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            sec_name = line[1:-1].strip()
            if not sec_name or '[' in sec_name or ']' in sec_name:
                raise PlayerBuildIdentityError(
                    f'malformed section header in {label} ({path}:{lineno}): {raw_line!r}'
                )
            if sec_name in sections:
                raise PlayerBuildIdentityError(
                    f'duplicate section [{sec_name}] in {label} ({path}:{lineno})'
                )
            sections[sec_name] = {}
            current = sec_name
            continue
        if '=' not in line:
            raise PlayerBuildIdentityError(
                f'malformed line in {label} ({path}:{lineno}): {raw_line!r}'
            )
        key, val = line.split('=', 1)
        key = key.strip()
        val = val.strip()
        if not key:
            raise PlayerBuildIdentityError(
                f'empty key in {label} ({path}:{lineno}): {raw_line!r}'
            )
        if current is None:
            # Top-level keys such as config_version=5 in project.godot.
            top = sections.setdefault('', {})
            if key in top:
                raise PlayerBuildIdentityError(
                    f'duplicate top-level key {key!r} in {label} ({path}:{lineno})'
                )
            top[key] = val
            continue
        if key in sections[current]:
            raise PlayerBuildIdentityError(
                f'duplicate key {key!r} in [{current}] of {label} ({path}:{lineno})'
            )
        sections[current][key] = val
    return sections


def _parse_godot_quoted_string(raw_val: str, *, context: str) -> str:
    s = raw_val.strip()
    if len(s) < 2 or not (s.startswith('"') and s.endswith('"')):
        raise PlayerBuildIdentityError(f'expected quoted string for {context}, got {raw_val!r}')
    try:
        parsed = json.loads(s)
    except json.JSONDecodeError as exc:
        raise PlayerBuildIdentityError(
            f'malformed quoted string for {context}: {raw_val!r} ({exc})'
        ) from exc
    if not isinstance(parsed, str) or not parsed.strip():
        raise PlayerBuildIdentityError(f'empty string for {context}: {raw_val!r}')
    return parsed


def _is_linux_x86_64_gdext_key(key: str, *, context: str) -> bool:
    tags = key.split('.')
    if not tags or any(not t or any(ch.isspace() for ch in t) for t in tags):
        raise PlayerBuildIdentityError(f'malformed GDExtension feature key {key!r} in {context}')
    return set(tags).isdisjoint(NON_LINUX_X86_64_GDEXT_TAGS)


def _resolve_client_library_path(client_dir: Path, raw_value: str, *, key: str) -> tuple[str, Path]:
    val = _parse_godot_quoted_string(raw_value, context=f'gw2rebuild.gdextension [libraries].{key}')
    if '\\' in val or '\n' in val or '\r' in val:
        raise PlayerBuildIdentityError(
            f'disallowed path characters in [libraries].{key}: {val!r}'
        )
    if val.startswith('res://'):
        rel = val[len('res://'):]
        if not rel or rel.startswith('/'):
            raise PlayerBuildIdentityError(f'invalid res:// path in [libraries].{key}: {val!r}')
        rel_path = Path(rel)
    elif '://' in val:
        raise PlayerBuildIdentityError(
            f'unsupported URI scheme in [libraries].{key}: {val!r} (must use res://)'
        )
    else:
        rel_path = Path(val)
        if rel_path.is_absolute():
            raise PlayerBuildIdentityError(
                f'absolute path disallowed in [libraries].{key}: {val!r} (must map inside client)'
            )
    if '..' in rel_path.parts:
        raise PlayerBuildIdentityError(
            f'path traversal disallowed in [libraries].{key}: {val!r}'
        )
    candidate = client_dir / rel_path
    if not candidate.exists():
        raise PlayerBuildIdentityError(
            f'GDExtension [libraries].{key} points to missing file: {val!r} ({candidate})'
        )
    resolved = candidate.resolve(strict=True)
    if not resolved.is_file():
        raise PlayerBuildIdentityError(
            f'GDExtension [libraries].{key} does not resolve to a regular file: {val!r} ({resolved})'
        )
    return val, resolved


def verify_client_gdextension_binding(client_dir: Path) -> dict:
    """Strictly verify a Godot client directory's Linux x86-64 GDExtension library binding.

    Parses `project.godot`, checks `.godot/extension_list.cfg` (when present), ensures
    `gw2rebuild.gdextension` is the sole non-symlink `.gdextension` file in the project,
    resolves all Linux x86-64 candidate `[libraries]` entries to a single verified
    rebuilt `player-build` shared object, and rejects dev builds, original binaries,
    ambiguous/mixed mappings, extra `.gdextension` files, or symlinked config files.
    """
    raw_dir = Path(client_dir)
    if not raw_dir.is_dir():
        raise PlayerBuildIdentityError(f'client directory not found: {raw_dir}')
    resolved_client = raw_dir.resolve()

    project_godot = resolved_client / 'project.godot'
    if project_godot.is_symlink():
        raise PlayerBuildIdentityError(f'project.godot must not be a symlink: {project_godot}')
    if not project_godot.is_file():
        raise PlayerBuildIdentityError(f'client directory missing project.godot: {project_godot}')
    proj_sections = _parse_godot_config_sections(project_godot, label='project.godot')
    if 'gdnative' in proj_sections:
        raise PlayerBuildIdentityError(
            f'unexpected [gdnative] section in project.godot: {project_godot}'
        )
    app_sec = proj_sections.get('application')
    if not isinstance(app_sec, dict) or 'run/main_scene' not in app_sec:
        raise PlayerBuildIdentityError(
            f'project.godot missing [application] run/main_scene: {project_godot}'
        )
    main_scene = _parse_godot_quoted_string(
        app_sec['run/main_scene'], context='project.godot [application].run/main_scene'
    )
    if not main_scene.startswith('res://') or '..' in Path(main_scene[len('res://'):]).parts:
        raise PlayerBuildIdentityError(
            f'invalid project.godot run/main_scene: {main_scene!r}'
        )

    gdext_files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(resolved_client, followlinks=False):
        cur = Path(dirpath)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in ('.godot', '.git'):
                continue
            dp = cur / d
            if dp.is_symlink():
                raise PlayerBuildIdentityError(
                    f'disallowed symlinked directory in client project: {dp}'
                )
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            if fname.lower().endswith('.gdextension'):
                fp = cur / fname
                gdext_files.append(fp.relative_to(resolved_client).as_posix())

    if gdext_files != ['gw2rebuild.gdextension']:
        raise PlayerBuildIdentityError(
            f'client project must contain exactly one GDExtension file '
            f'("gw2rebuild.gdextension"), found {gdext_files!r} in {resolved_client}'
        )

    ext_path = resolved_client / 'gw2rebuild.gdextension'
    if ext_path.is_symlink():
        raise PlayerBuildIdentityError(
            f'gw2rebuild.gdextension must not be a symlink: {ext_path}'
        )
    if not ext_path.is_file():
        raise PlayerBuildIdentityError(f'missing gw2rebuild.gdextension: {ext_path}')

    ext_list_cfg = resolved_client / '.godot' / 'extension_list.cfg'
    if ext_list_cfg.exists() or ext_list_cfg.is_symlink():
        if ext_list_cfg.is_symlink():
            raise PlayerBuildIdentityError(
                f'.godot/extension_list.cfg must not be a symlink: {ext_list_cfg}'
            )
        try:
            entries = [
                ln.strip()
                for ln in ext_list_cfg.read_text(encoding='utf-8').splitlines()
                if ln.strip() and not ln.strip().startswith(('#', ';'))
            ]
        except (OSError, UnicodeDecodeError) as exc:
            raise PlayerBuildIdentityError(
                f'cannot read .godot/extension_list.cfg ({ext_list_cfg}): {exc}'
            ) from exc
        if entries != ['res://gw2rebuild.gdextension']:
            raise PlayerBuildIdentityError(
                f'unexpected .godot/extension_list.cfg entries in {ext_list_cfg}: '
                f'{entries!r} (expected ["res://gw2rebuild.gdextension"])'
            )

    ext_sections = _parse_godot_config_sections(ext_path, label='gw2rebuild.gdextension')
    cfg_sec = ext_sections.get('configuration')
    if not isinstance(cfg_sec, dict) or 'entry_symbol' not in cfg_sec:
        raise PlayerBuildIdentityError(
            f'gw2rebuild.gdextension missing [configuration].entry_symbol: {ext_path}'
        )
    entry_symbol = _parse_godot_quoted_string(
        cfg_sec['entry_symbol'], context='gw2rebuild.gdextension [configuration].entry_symbol'
    )
    if entry_symbol != 'gdext_rust_init':
        raise PlayerBuildIdentityError(
            f'unexpected gw2rebuild.gdextension entry_symbol: {entry_symbol!r} '
            '(expected "gdext_rust_init")'
        )

    deps_sec = ext_sections.get('dependencies')
    if isinstance(deps_sec, dict):
        linux_dep_keys = sorted(
            k for k in deps_sec
            if _is_linux_x86_64_gdext_key(k, context='gw2rebuild.gdextension [dependencies]')
        )
        if linux_dep_keys:
            raise PlayerBuildIdentityError(
                f'unexpected Linux x86-64 [dependencies] entries in {ext_path}: {linux_dep_keys}'
            )

    libs_sec = ext_sections.get('libraries')
    if not isinstance(libs_sec, dict) or not libs_sec:
        raise PlayerBuildIdentityError(
            f'gw2rebuild.gdextension missing [libraries] section: {ext_path}'
        )

    missing_std = [k for k in REQUIRED_LINUX_X86_64_GDEXT_KEYS if k not in libs_sec]
    if missing_std:
        raise PlayerBuildIdentityError(
            f'gw2rebuild.gdextension missing required Linux x86-64 [libraries] keys '
            f'{missing_std} in {ext_path}'
        )

    linux_mappings: dict[str, tuple[str, Path]] = {}
    for key, raw_val in libs_sec.items():
        if _is_linux_x86_64_gdext_key(key, context='gw2rebuild.gdextension [libraries]'):
            linux_mappings[key] = _resolve_client_library_path(
                resolved_client, raw_val, key=key
            )

    unique_resolved = {resolved for _, resolved in linux_mappings.values()}
    if len(unique_resolved) != 1:
        detail = {k: f'{raw} -> {res}' for k, (raw, res) in sorted(linux_mappings.items())}
        raise PlayerBuildIdentityError(
            f'ambiguous Linux x86-64 GDExtension mapping in {ext_path}: '
            f'candidate keys resolve to {len(unique_resolved)} distinct files: {detail}'
        )

    resolved_so = next(iter(unique_resolved))
    unique_raw_values = sorted({raw for raw, _ in linux_mappings.values()})
    requested_library = unique_raw_values[0] if len(unique_raw_values) == 1 else ','.join(unique_raw_values)
    identity = verify_player_build_so(resolved_so)

    return {
        'client_dir': resolved_client,
        'project_godot': project_godot,
        'gdextension_path': ext_path,
        'requested_library': requested_library,
        'linux_library_keys': sorted(linux_mappings.keys()),
        'resolved_library': resolved_so,
        'identity': identity,
    }


def verify_runtime_library_probe(
    runtime_probe: dict,
    *,
    side: str,
    expected_so: Path,
    expected_sha256: str,
    project_dir: Path,
    godot_exe: Path | None = None,
) -> dict:
    """Verify same-process ClassDB and Linux `/proc/self/maps` library loading."""
    if not isinstance(runtime_probe, dict):
        raise PlayerBuildIdentityError(f'{side}: missing runtime_probe in Godot output')
    if runtime_probe.get('has_graphwar_root_node') is not True:
        raise PlayerBuildIdentityError(
            f'{side}: GraphwarRootNode class not registered in Godot ClassDB: {runtime_probe!r}'
        )
    if runtime_probe.get('has_dev_diagnostics') is not False:
        raise PlayerBuildIdentityError(
            f'{side}: REJECTED runtime dev diagnostics method '
            f'GraphwarRootNode.live_state_snapshot detected in live Godot process!'
        )
    if runtime_probe.get('maps_readable') is not True:
        raise PlayerBuildIdentityError(
            f'{side}: /proc/self/maps was not readable inside Godot process; '
            'cannot verify actual loaded shared library'
        )
    mapped_exec = runtime_probe.get('mapped_exec_paths')
    if not isinstance(mapped_exec, list) or not all(isinstance(p, str) for p in mapped_exec):
        raise PlayerBuildIdentityError(f'{side}: malformed mapped_exec_paths: {mapped_exec!r}')

    expected_real = str(Path(expected_so).resolve())
    project_real = str(Path(project_dir).resolve())
    ignored_exes = {str(GODOT_BIN.resolve())}
    if godot_exe is not None:
        ignored_exes.add(str(Path(godot_exe).resolve()))

    deleted_hits = [
        p for p in mapped_exec
        if p.endswith(' (deleted)') and (expected_real in p or p.startswith(project_real + '/'))
    ]
    if deleted_hits:
        raise PlayerBuildIdentityError(
            f'{side}: deleted executable mapping detected in Godot process: {deleted_hits}'
        )
    if expected_real not in mapped_exec:
        raise PlayerBuildIdentityError(
            f'{side}: expected library {expected_real} not found in live Godot '
            f'/proc/self/maps executable mappings: {mapped_exec}'
        )

    actual_sha = sha256_file(Path(expected_real))
    if actual_sha != expected_sha256:
        raise PlayerBuildIdentityError(
            f'{side}: loaded library sha256 changed or mismatched: '
            f'expected {expected_sha256}, observed {actual_sha} ({expected_real})'
        )
    if side == 'rebuilt' and actual_sha == ORIG_SO_SHA256:
        raise PlayerBuildIdentityError(
            f'{side}: REJECTED original Linux 2.0.60 binary loaded on rebuilt side: {expected_real}'
        )

    for other in mapped_exec:
        if other == expected_real or other in ignored_exes:
            continue
        if other.startswith(project_real + '/'):
            raise PlayerBuildIdentityError(
                f'{side}: unexpected extra executable mapped from project directory: {other}'
            )
        other_path = Path(other)
        if not other_path.is_file():
            continue
        try:
            with other_path.open('rb') as fh:
                magic = fh.read(4)
        except OSError:
            continue
        if magic != b'\x7fELF':
            continue
        try:
            exports = read_nm_defined_exports(other_path)
        except PlayerBuildIdentityError:
            continue
        gw2_syms = sorted(s for s in exports if s.startswith('gw2_'))
        if 'gdext_rust_init' in exports or gw2_syms:
            raise PlayerBuildIdentityError(
                f'{side}: unexpected extra GDExtension/dev library loaded in Godot process: '
                f'{other} (gdext_rust_init={"gdext_rust_init" in exports}, gw2={gw2_syms})'
            )

    return {
        'actual_loaded_so_path': expected_real,
        'actual_loaded_so_sha256': actual_sha,
        'runtime_classdb_dev_diagnostics': False,
        'runtime_maps_verified': True,
    }


def build_artifact_identity(
    identity: dict,
    source: str,
    strict_rebuilt_sha: bool,
    *,
    requested_client: str | None = None,
    requested_library: str | None = None,
    resolved_gdextension_library: str | None = None,
    actual_loaded_so_path: str | None = None,
    actual_loaded_so_sha256: str | None = None,
    runtime_classdb_dev_diagnostics: bool | None = None,
    runtime_maps_verified: bool | None = None,
    used_controlled_stage_copy: bool | None = None,
) -> dict:
    out = {
        'rebuilt_so_path': identity['label'],
        'rebuilt_so_sha256': identity['sha256'],
        'rebuilt_so_source': source,
        'platform': identity['platform'],
        'defined_exports': list(identity['defined_exports']),
        'exports_verified': bool(identity['exports_verified']),
        'strict_rebuilt_sha': bool(strict_rebuilt_sha),
    }
    if requested_client is not None:
        out['requested_client'] = requested_client
    if requested_library is not None:
        out['requested_library'] = requested_library
    if resolved_gdextension_library is not None:
        out['resolved_gdextension_library'] = resolved_gdextension_library
    if actual_loaded_so_path is not None:
        out['actual_loaded_so_path'] = actual_loaded_so_path
    if actual_loaded_so_sha256 is not None:
        out['actual_loaded_so_sha256'] = actual_loaded_so_sha256
    if runtime_classdb_dev_diagnostics is not None:
        out['runtime_classdb_dev_diagnostics'] = bool(runtime_classdb_dev_diagnostics)
    if runtime_maps_verified is not None:
        out['runtime_maps_verified'] = bool(runtime_maps_verified)
    if used_controlled_stage_copy is not None:
        out['used_controlled_stage_copy'] = bool(used_controlled_stage_copy)
    return out


def _normalize_coord_value(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return 0.0 if f == 0.0 else f


def _normalize_entity(ent, *, require_room_entity: bool = False):
    if isinstance(ent, (list, tuple)) and len(ent) == 2:
        if require_room_entity:
            return None
        x = _normalize_coord_value(ent[0])
        y = _normalize_coord_value(ent[1])
        if x is None or y is None:
            return None
        return [x, y]
    if isinstance(ent, dict):
        if any(k not in ent for k in ROOM_ENTITY_REQUIRED_KEYS):
            return None
        eid = ent['entity_id']
        if isinstance(eid, bool) or not isinstance(eid, int):
            return None
        pos_x = _normalize_coord_value(ent['pos_x'])
        pos_y = _normalize_coord_value(ent['pos_y'])
        radius = _normalize_coord_value(ent['radius'])
        if pos_x is None or pos_y is None or radius is None or radius <= 0.0:
            return None
        out = {
            'entity_id': eid,
            'pos_x': pos_x,
            'pos_y': pos_y,
            'radius': radius,
        }
        for k in sorted(ent.keys()):
            if k in out:
                continue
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


def _normalize_entities(entities, *, require_room_entity: bool = False):
    if not isinstance(entities, list) or not entities:
        return None
    norm = []
    kind = None
    for ent in entities:
        item = _normalize_entity(ent, require_room_entity=require_room_entity)
        if item is None:
            return None
        item_kind = dict if isinstance(item, dict) else list
        if kind is None:
            kind = item_kind
        elif kind is not item_kind:
            return None
        norm.append(item)
    return norm


def _validate_expressions_side(exprs, *, require_non_empty: bool) -> bool:
    if not isinstance(exprs, list):
        return False
    if not all(isinstance(s, str) and s.strip() != '' for s in exprs):
        return False
    if require_non_empty and not exprs:
        return False
    return True


def _validate_scripted_frames_side(frames) -> bool:
    if not isinstance(frames, list) or not frames:
        return False
    for frame in frames:
        if not isinstance(frame, dict) or not frame:
            return False
        if not all(isinstance(k, str) and k.strip() != '' for k in frame.keys()):
            return False
    return True


def _validate_outbound_requests_side(
    reqs,
    *,
    require_non_empty: bool,
    submitted_expressions: list[str] | None = None,
) -> tuple[bool, str | None]:
    if not isinstance(reqs, list):
        return False, 'must be a list'
    if not all(isinstance(r, dict) and r for r in reqs):
        return False, 'entries must be non-empty dicts'
    if not require_non_empty:
        return True, None
    if not reqs:
        return False, 'empty outbound_requests'
    update_fns: list[str] = []
    has_fire = False
    for r in reqs:
        upd = r.get('FunctionUpdateRequest')
        if isinstance(upd, dict):
            fn = upd.get('function')
            if isinstance(fn, str) and fn.strip() != '':
                update_fns.append(fn)
        fire = r.get('FunctionFireRequest')
        if isinstance(fire, dict):
            has_fire = True
    if not update_fns:
        return False, 'missing non-empty FunctionUpdateRequest'
    if not has_fire:
        return False, 'missing FunctionFireRequest'
    if submitted_expressions:
        missing = [expr for expr in submitted_expressions if expr not in update_fns]
        if missing:
            return False, f'outbound FunctionUpdateRequest missing submitted expressions {missing!r}'
    return True, None


def verify_fixed_input_pair(
    orig_raw: dict,
    rebuilt_raw: dict,
    *,
    require_expressions: bool = True,
    require_scripted_frames: bool = False,
    require_room_entities: bool = False,
    require_outbound_requests: bool = False,
    raise_on_mismatch: bool = False,
) -> dict:
    """Verify whether original and rebuilt sides ran on identical fixed inputs.

    Rejects (returns ``ok=False`` with explicit ``reasons``, or raises
    ``FixedInputMismatchError`` when ``raise_on_mismatch=True``) whenever initial
    entity coordinates, submitted expressions, scripted room frames, or outbound
    room requests differ, are malformed, or are missing across sides, regardless
    of whether normalized flow outputs matched.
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
        norm_orig_ent = _normalize_entities(
            orig_entities, require_room_entity=require_room_entities
        )
        norm_rebuilt_ent = _normalize_entities(
            rebuilt_entities, require_room_entity=require_room_entities
        )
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
        orig_exprs_ok = _validate_expressions_side(
            orig_exprs, require_non_empty=require_expressions
        )
        rebuilt_exprs_ok = _validate_expressions_side(
            rebuilt_exprs, require_non_empty=require_expressions
        )
        if not (orig_exprs_ok and rebuilt_exprs_ok):
            reasons.append(
                f'missing, empty, or malformed submitted_expressions: orig={orig_exprs!r}, '
                f'rebuilt={rebuilt_exprs!r}'
            )
        elif orig_exprs != rebuilt_exprs:
            reasons.append(
                f'submitted_expressions differ: orig={orig_exprs!r} vs rebuilt={rebuilt_exprs!r}'
            )

        if (
            require_scripted_frames
            or 'scripted_frames' in orig_raw
            or 'scripted_frames' in rebuilt_raw
        ):
            orig_frames = orig_raw.get('scripted_frames')
            rebuilt_frames = rebuilt_raw.get('scripted_frames')
            if not (
                _validate_scripted_frames_side(orig_frames)
                and _validate_scripted_frames_side(rebuilt_frames)
            ):
                reasons.append(
                    f'missing, empty, or malformed scripted_frames: '
                    f'orig={orig_frames!r}, rebuilt={rebuilt_frames!r}'
                )
            elif orig_frames != rebuilt_frames:
                reasons.append(
                    f'scripted_frames differ (orig={len(orig_frames)} frames vs '
                    f'rebuilt={len(rebuilt_frames)} frames)'
                )

        has_combined_reqs = (
            require_outbound_requests
            or 'outbound_requests' in orig_raw
            or 'outbound_requests' in rebuilt_raw
        )
        if has_combined_reqs:
            orig_reqs = orig_raw.get('outbound_requests')
            rebuilt_reqs = rebuilt_raw.get('outbound_requests')
            o_ok, o_err = _validate_outbound_requests_side(
                orig_reqs,
                require_non_empty=require_expressions,
                submitted_expressions=orig_exprs if orig_exprs_ok else None,
            )
            r_ok, r_err = _validate_outbound_requests_side(
                rebuilt_reqs,
                require_non_empty=require_expressions,
                submitted_expressions=rebuilt_exprs if rebuilt_exprs_ok else None,
            )
            if not (o_ok and r_ok):
                reasons.append(
                    f'invalid outbound_requests: orig={o_err or "ok"}, rebuilt={r_err or "ok"}'
                )
            elif orig_reqs != rebuilt_reqs:
                reasons.append(
                    f'outbound_requests differ: orig={orig_reqs!r} vs rebuilt={rebuilt_reqs!r}'
                )

        if (
            'function_update_requests' in orig_raw
            or 'function_update_requests' in rebuilt_raw
            or 'function_fire_requests' in orig_raw
            or 'function_fire_requests' in rebuilt_raw
        ):
            orig_upd = orig_raw.get('function_update_requests')
            rebuilt_upd = rebuilt_raw.get('function_update_requests')
            orig_fire = orig_raw.get('function_fire_requests')
            rebuilt_fire = rebuilt_raw.get('function_fire_requests')
            split_valid = (
                isinstance(orig_upd, list)
                and isinstance(rebuilt_upd, list)
                and isinstance(orig_fire, list)
                and isinstance(rebuilt_fire, list)
                and all(isinstance(x, dict) and x for x in orig_upd + rebuilt_upd + orig_fire + rebuilt_fire)
            )
            if not split_valid:
                reasons.append('malformed function_update_requests / function_fire_requests')
            elif require_expressions and (
                not orig_upd or not rebuilt_upd or not orig_fire or not rebuilt_fire
            ):
                reasons.append(
                    'empty function_update_requests or function_fire_requests when submission is required'
                )
            elif orig_upd != rebuilt_upd or orig_fire != rebuilt_fire:
                reasons.append('function_update_requests or function_fire_requests differ across sides')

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
                f'{scenario}: raw_observations[{side!r}].initial_entities missing or malformed: '
                f'{rec.get("initial_entities")!r}'
            )
        exprs = rec.get('submitted_expressions')
        if not _validate_expressions_side(exprs, require_non_empty=True):
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].submitted_expressions missing, empty, or malformed: '
                f'{exprs!r}'
            )
        if expected_turns is not None and len(exprs) != expected_turns:
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].submitted_expressions count '
                f'{len(exprs)} != expected turns {expected_turns}'
            )
        raw_offset = rec.get('raw_offset_label')
        if not isinstance(raw_offset, str) or raw_offset == '':
            raise AssertionError(
                f'{scenario}: raw_observations[{side!r}].raw_offset_label must be non-empty str: '
                f'{raw_offset!r}'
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


def stage_player_project(stage: Path, pck_path: Path, rebuilt_so: Path) -> None:
    stage.mkdir(parents=True, exist_ok=True)
    stage_views(REPO_ROOT / 'client', stage)
    prepare_assets(pck_path, stage / 'assets')
    stage_sounds(stage)
    shutil.copyfile(rebuilt_so, stage / 'libgw2_rebuild.so')


def stage_rebuilt(work: Path, rebuilt_so: Path) -> Path:
    stage = work / 'rebuilt_client'
    stage_player_project(stage, GAME_DIR / 'Graphwar.pck', rebuilt_so)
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
    verify_sounds(stage)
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
    *,
    expected_so: Path | None = None,
    expected_sha256: str | None = None,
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
        godot_exe = side_dir / 'Graphwar.x86_64'
        cmd = [
            'xvfb-run', '-a', '-s', ' '.join([*screen_args(), '-nolisten', 'tcp']),
            str(godot_exe),
            '--main-pack', str(side_dir / 'Graphwar.pck'),
            '--rendering-driver', 'opengl3',
            '--resolution', '1920x1160',
            '--max-fps', '60',
            '--disable-crash-handler',
            '--script', str(script_path),
        ]
    else:
        godot_exe = GODOT_BIN
        cmd = [
            'xvfb-run', '-a', '-s', ' '.join([*screen_args(), '-nolisten', 'tcp']),
            str(godot_exe),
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
    if expected_so is not None and expected_sha256 is not None:
        runtime_info = verify_runtime_library_probe(
            raw.get('runtime_probe'),
            side=side,
            expected_so=expected_so,
            expected_sha256=expected_sha256,
            project_dir=side_dir,
            godot_exe=godot_exe,
        )
    else:
        runtime_info = None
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
    if runtime_info is not None:
        return ordered_stages, raw_obs, runtime_info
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
        requested_library=str(rebuilt_so),
        used_controlled_stage_copy=True,
    )

    print(
        '[dual-end] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={rebuilt_so_sha} source={rebuilt_so_source} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'strict_rebuilt_sha={artifact_identity["strict_rebuilt_sha"]} '
        f'used_controlled_stage_copy={artifact_identity["used_controlled_stage_copy"]} '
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
        staged_binding = verify_client_gdextension_binding(rebuilt_dir)
        if staged_binding['identity']['sha256'] != rebuilt_so_sha:
            raise PlayerBuildIdentityError(
                f'staged client library sha256 mismatch: '
                f'{staged_binding["identity"]["sha256"]} != {rebuilt_so_sha}'
            )
        staged_so = staged_binding['resolved_library']
        artifact_identity['resolved_gdextension_library'] = str(staged_so)
        script_path = work / 'pilot.gd'
        script_path.write_text(GD_SCRIPT, encoding='utf-8')

        for cid, cfg in selected:
            orig_stages, orig_raw, _orig_rt = run_side_case(
                'original', orig_dir, script_path, work, cid, cfg, png_dir,
                expected_so=orig_dir / 'libgraphwarrust.so',
                expected_sha256=orig_so_sha,
            )
            rebuilt_stages, rebuilt_raw, rebuilt_rt = run_side_case(
                'rebuilt', rebuilt_dir, script_path, work, cid, cfg, png_dir,
                expected_so=staged_so,
                expected_sha256=rebuilt_so_sha,
            )
            row_artifact_identity = dict(artifact_identity)
            row_artifact_identity.update(rebuilt_rt)
            artifact_identity.update(rebuilt_rt)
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
                'artifact_identity': row_artifact_identity,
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


def dump_fixture(rows: list[dict]) -> str:
    """Keep the live paths for diagnostics, but store only portable identities in Git."""
    portable = []
    for index, row in enumerate(rows):
        validate_pilot_row(row, index, side_label='write')
        ai = dict(row['artifact_identity'])
        label = Path(ai['rebuilt_so_path'])
        if label.is_absolute() or '.agent-work' in label.parts or '..' in label.parts:
            label = Path(label.name)
        ai['rebuilt_so_path'] = ai['requested_library'] = label.as_posix()
        # Both names were checked before making the project path relative.
        staged = 'res://' + Path(ai['actual_loaded_so_path']).name
        ai['resolved_gdextension_library'] = ai['actual_loaded_so_path'] = staged
        portable.append(dict(row, artifact_identity=ai))
    return dump_jsonl(portable)


def validate_pilot_row(
    row: dict,
    idx: int,
    *,
    side_label: str,
    allow_legacy_schema: bool = False,
) -> bool:
    """Validate a single pilot truth row (either expected fixture or live run) before stripping.

    Returns True iff the row uses the pre-Wave-I legacy schema (only allowed when
    ``allow_legacy_schema=True``). Raises AssertionError on any contract violation.
    """
    if not isinstance(row, dict):
        raise AssertionError(f'row {idx} [{side_label}]: row must be a JSON object')
    scenario = row.get('scenario')
    if not isinstance(scenario, str) or not scenario.strip():
        raise AssertionError(f'row {idx} [{side_label}]: missing or invalid scenario: {scenario!r}')
    cfg = row.get('config')
    if not isinstance(cfg, dict):
        raise AssertionError(f'row {idx} ({scenario}) [{side_label}]: missing config dict')
    turns = cfg.get('turns')
    if isinstance(turns, bool) or not isinstance(turns, int) or turns <= 0:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: invalid config.turns: {turns!r}'
        )
    if row.get('orig_so_sha256') != ORIG_SO_SHA256:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: orig_so_sha256 mismatch: '
            f'{row.get("orig_so_sha256")!r}'
        )
    if row.get('pck_sha256') != PCK_SHA256:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: pck_sha256 mismatch: '
            f'{row.get("pck_sha256")!r}'
        )
    top_sha = row.get('rebuilt_so_sha256')
    if not _is_sha256_hex(top_sha):
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: invalid rebuilt_so_sha256: {top_sha!r}'
        )
    if top_sha == ORIG_SO_SHA256:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: rebuilt_so_sha256 must not equal '
            f'ORIG_SO_SHA256 ({ORIG_SO_SHA256})'
        )

    if 'comparison_mode' not in row:
        if allow_legacy_schema:
            return True
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: missing current-schema field '
            '"comparison_mode" (pass --allow-legacy-fixture only for pre-Wave-I fixtures)'
        )

    if row.get('comparison_mode') != COMPARISON_MODE_SAME_POLICY:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: invalid comparison_mode: '
            f'{row.get("comparison_mode")!r} (expected {COMPARISON_MODE_SAME_POLICY!r})'
        )

    ai = row.get('artifact_identity')
    if not isinstance(ai, dict):
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: missing or invalid artifact_identity: {ai!r}'
        )
    defined_exports = ai.get('defined_exports')
    nested_sha = ai.get('rebuilt_so_sha256')
    if (
        ai.get('exports_verified') is not True
        or ai.get('platform') != PLAYER_BUILD_PLATFORM
        or not isinstance(defined_exports, list)
        or len(defined_exports) != len(EXPECTED_PLAYER_BUILD_EXPORTS)
        or set(defined_exports) != EXPECTED_PLAYER_BUILD_EXPORTS
        or not _is_sha256_hex(nested_sha)
        or nested_sha == ORIG_SO_SHA256
        or nested_sha != top_sha
        or not isinstance(ai.get('rebuilt_so_path'), str)
        or not ai['rebuilt_so_path'].strip()
        or not isinstance(ai.get('rebuilt_so_source'), str)
        or not ai['rebuilt_so_source'].strip()
    ):
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: invalid or inconsistent artifact_identity '
            f'(top_sha={top_sha!r}, nested_sha={nested_sha!r}): {ai!r}'
        )
    # These attestations are emitted on every staged campaign run. Check each
    # side independently before ignoring machine-local paths in the comparison.
    loaded = ai.get('actual_loaded_so_path')
    requested = ai.get('requested_library')
    if (
        ai.get('runtime_maps_verified') is not True
        or ai.get('used_controlled_stage_copy') is not True
        or ai.get('runtime_classdb_dev_diagnostics') is not False
        or ai.get('actual_loaded_so_sha256') != top_sha
        or not isinstance(loaded, str)
        or Path(loaded).name != 'libgw2_rebuild.so'
        or loaded != ai.get('resolved_gdextension_library')
        or not isinstance(requested, str)
        or not requested.strip()
        or Path(requested).name != Path(ai['rebuilt_so_path']).name
    ):
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}]: missing or inconsistent runtime library evidence: {ai!r}'
        )

    validate_raw_observations(
        row.get('raw_observations'),
        f'{scenario} [{side_label}]',
        expected_turns=turns,
    )
    computed_parity = classify_input_parity(
        row['raw_observations']['orig'],
        row['raw_observations']['rebuilt'],
    )
    if row.get('input_parity') != computed_parity:
        raise AssertionError(
            f'row {idx} ({scenario}) [{side_label}] input_parity inconsistent: '
            f'recorded {row.get("input_parity")!r}, computed {computed_parity!r}'
        )
    return False


def check_fixture(
    rows: list[dict],
    strict_rebuilt_sha: bool,
    fixture_path: Path = OUT,
    *,
    allow_legacy_fixture: bool = False,
) -> None:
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
        exp_is_legacy = validate_pilot_row(
            exp, idx, side_label='fixture', allow_legacy_schema=allow_legacy_fixture
        )
        validate_pilot_row(
            got, idx, side_label='live', allow_legacy_schema=False
        )
        if exp['scenario'] != got['scenario']:
            raise AssertionError(
                f'row {idx}: scenario mismatch: expected {exp["scenario"]!r}, got {got["scenario"]!r}'
            )
        if strict_rebuilt_sha:
            if got['rebuilt_so_sha256'] != exp['rebuilt_so_sha256']:
                raise AssertionError(
                    f"row {idx} ({got['scenario']}) rebuilt_so_sha256 mismatch: "
                    f"expected {exp['rebuilt_so_sha256']}, got {got['rebuilt_so_sha256']}"
                )
            if not exp_is_legacy:
                exp_nested = exp['artifact_identity']['rebuilt_so_sha256']
                got_nested = got['artifact_identity']['rebuilt_so_sha256']
                if got_nested != exp_nested or exp_nested != exp['rebuilt_so_sha256']:
                    raise AssertionError(
                        f"row {idx} ({got['scenario']}) nested artifact_identity.rebuilt_so_sha256 mismatch: "
                        f"expected {exp_nested}, got {got_nested}"
                    )
        exp_cmp = strip_nondeterministic(exp)
        got_cmp = strip_nondeterministic(got)
        if exp_is_legacy:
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
            '(allowed explicitly via --allow-legacy-fixture); run --write to upgrade',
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
        '--allow-legacy-fixture',
        action='store_true',
        help='Allow checking against a pre-Wave-I fixture missing comparison_mode/raw_observations',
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
        text = dump_fixture(rows)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding='utf-8')
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        print(f'[dual-end] wrote {out_path} ({len(rows)} rows, sha256={digest})', flush=True)
    elif args.check:
        try:
            check_fixture(
                rows,
                strict_rebuilt_sha=args.strict_rebuilt_sha,
                fixture_path=out_path,
                allow_legacy_fixture=args.allow_legacy_fixture,
            )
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
