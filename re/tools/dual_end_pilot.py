#!/usr/bin/env python3
"""Same-input dual-end pilot verification: original Linux 2.0.60 vs rebuilt player-build.

Executes BOTH:
  1. Unmodified original Linux binary (`.reference/game/libgraphwarrust.so` +
     `.reference/game/Graphwar.pck` inside `.reference/godot/Godot_v4.7.2-stable_linux.x86_64`)
  2. Real rebuilt `player-build` library (`cargo build --frozen --release -p gw2-rebuild
     --lib --no-default-features --features player-build`) staged into an isolated copy of
     `client/` with assets verified and extracted from the exact same `Graphwar.pck`

under identical viewport (`1920x1160`), OpenGL3 software renderer (`Xvfb` + Mesa `llvmpipe`),
isolated per-run temporary `HOME` / XDG directories under `.agent-work/dual-end-pilot/`,
loopback/offline local gameplay (`GW2_BROKER_ADDR=off`), and identical GDScript input
sequences across four campaign pilot scenarios:

  - `level7_auto_restart`: `level_7` (`turn_limit=1`, `save_init="level_6"`) miss (`sqrt(x)`)
    -> turn-limit exhaustion `EndGamePopUp` -> ~5 s auto-return -> restart `level_7`.
  - `level7_exit_restart`: `level_7` (`turn_limit=1`, `save_init="level_6"`) finite miss
    (`±20*x`) -> turn-limit exhaustion `EndGamePopUp` -> manual `exit_play` click -> restart `level_7`.
  - `level1_multiturn_auto`: `level_1` (`turn_limit=5`, `save_init="level_0"`) 5 misses
    (`sqrt(x)`) -> `TimerLabel` countdown `5..0` -> `EndGamePopUp` -> auto-return -> restart `level_1`.
  - `level0_hit_win_auto_restart`: `level_0` (`turn_limit=None`, fresh no-save start)
    deterministic target-hitting formula (`%.7f*x` from live soldier/target coordinates)
    -> hit target -> `EndGamePopUp` victory -> auto-return -> `campaign.save="level_0"` &
    `level_1` unlock -> restart `level_0`.

Every observed difference between original and rebuilt `player-build` is recorded verbatim
in `divergences` with the chronologically earliest entry highlighted as `first_divergence`.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import socket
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


def verify_original_assets():
    so_path = GAME_DIR / 'libgraphwarrust.so'
    pck_path = GAME_DIR / 'Graphwar.pck'
    assert so_path.is_file(), f'missing original library: {so_path}'
    assert pck_path.is_file(), f'missing original pck: {pck_path}'
    assert GODOT_BIN.is_file(), f'missing Godot binary: {GODOT_BIN}'
    so_hash = sha256_file(so_path)
    pck_hash = sha256_file(pck_path)
    assert so_hash == ORIG_SO_SHA256, f'libgraphwarrust.so sha256 mismatch: {so_hash}'
    assert pck_hash == PCK_SHA256, f'Graphwar.pck sha256 mismatch: {pck_hash}'
    return so_hash, pck_hash


def resolve_rebuilt_so(explicit: Path | None, force_build: bool) -> Path:
    if explicit is not None:
        p = explicit.resolve()
        if not p.is_file():
            raise FileNotFoundError(f'--rebuilt-so not found: {p}')
        return p

    target_dir_env = os.environ.get('CARGO_TARGET_DIR')
    candidates = []
    if target_dir_env:
        candidates.append(Path(target_dir_env) / 'release/libgw2_rebuild.so')
    candidates.extend([
        REPO_ROOT / '.agent-work/target/release/libgw2_rebuild.so',
        REPO_ROOT / 'target/release/libgw2_rebuild.so',
    ])
    if not force_build:
        for cand in candidates:
            if cand.is_file():
                return cand.resolve()

    target_dir = Path(target_dir_env) if target_dir_env else (REPO_ROOT / '.agent-work/target')
    env = os.environ.copy()
    cargo_home = REPO_ROOT / '.reference/cargo-home'
    if 'CARGO_HOME' not in env and cargo_home.is_dir():
        env['CARGO_HOME'] = str(cargo_home)
    env['CARGO_TARGET_DIR'] = str(target_dir)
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
    return built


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

    # Normalize random-y0 OffsetLabel deterministically while preserving format mismatches.
    ep = dict(stages['endgame_popup'])
    ep['offset_label'] = normalize_offset_label(ep.get('offset_label'), cfg['mode'])
    stages['endgame_popup'] = ep
    stages['return_timing'] = evaluate_return_timing(timing, cfg['exit_mode'])

    ordered_stages = {k: stages[k] for k in STAGE_ORDER}
    return ordered_stages, timing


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


def collect(rebuilt_so_arg: Path | None, force_build: bool, save_pngs: bool, scenario_filter: list[str] | None):
    orig_so_sha, pck_sha = verify_original_assets()
    rebuilt_so = resolve_rebuilt_so(rebuilt_so_arg, force_build)
    rebuilt_so_sha = sha256_file(rebuilt_so)
    net_ifaces = sorted(n for _, n in socket.if_nameindex())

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
            orig_stages, orig_t = run_side_case('original', orig_dir, script_path, work, cid, cfg, png_dir)
            rebuilt_stages, rebuilt_t = run_side_case('rebuilt', rebuilt_dir, script_path, work, cid, cfg, png_dir)
            matched, divergences, first_div = compare_sides(orig_stages, rebuilt_stages)
            live_timings[cid] = {'original': orig_t, 'rebuilt': rebuilt_t}
            row = {
                'scenario': cid,
                'viewport': [1920, 1160],
                'renderer': 'opengl3',
                'orig_so_sha256': orig_so_sha,
                'pck_sha256': pck_sha,
                'rebuilt_so_sha256': rebuilt_so_sha,
                'config': cfg,
                'original': orig_stages,
                'rebuilt': rebuilt_stages,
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
                f'[dual-end] {cid}: {status} matched={len(matched)} '
                f'orig_ms_sub={orig_t["ms_from_submit"]} rebuilt_ms_sub={rebuilt_t["ms_from_submit"]} '
                f'orig_panel={str(orig_stages["render_popup"]["inner_crop_rgba_sha256"])[:12]} '
                f'rebuilt_panel={str(rebuilt_stages["render_popup"]["inner_crop_rgba_sha256"])[:12]} '
                f'first_divergence={fd_desc}',
                flush=True,
            )
    meta = {
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'rebuilt_so_sha256': rebuilt_so_sha,
        'rebuilt_so_path': str(rebuilt_so),
        'net_interfaces': net_ifaces,
        'timings': live_timings,
    }
    return rows, meta


def strip_rebuilt_sha(row: dict) -> dict:
    r = dict(row)
    r.pop('rebuilt_so_sha256', None)
    return r


def dump_jsonl(rows: list[dict]) -> str:
    return ''.join(json.dumps(r, sort_keys=True, separators=(',', ':')) + '\n' for r in rows)


def check_fixture(rows: list[dict], strict_rebuilt_sha: bool) -> None:
    if not OUT.is_file():
        raise FileNotFoundError(f'truth fixture missing: {OUT}')
    expected = [json.loads(line) for line in OUT.read_text(encoding='utf-8').splitlines() if line.strip()]
    if len(expected) != len(rows):
        raise AssertionError(f'row count mismatch: expected {len(expected)}, got {len(rows)}')
    for idx, (exp, got) in enumerate(zip(expected, rows)):
        assert got['orig_so_sha256'] == ORIG_SO_SHA256
        assert got['pck_sha256'] == PCK_SHA256
        assert exp['orig_so_sha256'] == ORIG_SO_SHA256
        assert exp['pck_sha256'] == PCK_SHA256
        assert len(got['rebuilt_so_sha256']) == 64
        if strict_rebuilt_sha and got['rebuilt_so_sha256'] != exp['rebuilt_so_sha256']:
            raise AssertionError(
                f"row {idx} ({got['scenario']}) rebuilt_so_sha256 mismatch: "
                f"expected {exp['rebuilt_so_sha256']}, got {got['rebuilt_so_sha256']}"
            )
        exp_cmp = strip_rebuilt_sha(exp)
        got_cmp = strip_rebuilt_sha(got)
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
    print(
        f'[dual-end] CHECK PASS ({len(rows)} scenarios verified live against {OUT.name}; '
        f'rebuilt_so_sha256_exact={rebuilt_sha_match})',
        flush=True,
    )


def main():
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
        help='Run both sides live and write re/fixtures/dual_end_pilot_truth.jsonl',
    )
    mode.add_argument(
        '--check',
        action='store_true',
        help='Run both sides live and verify deterministic parity & divergence records against dual_end_pilot_truth.jsonl',
    )
    parser.add_argument(
        '--rebuilt-so',
        type=Path,
        default=None,
        help='Path to rebuilt player-build libgw2_rebuild.so (auto-detected or built if omitted)',
    )
    parser.add_argument(
        '--build',
        action='store_true',
        help='Force rebuilding release player-build libgw2_rebuild.so before running',
    )
    parser.add_argument(
        '--save-pngs',
        action='store_true',
        help='Save popup PNG captures under .agent-work/dual-end-pilot/pngs/',
    )
    parser.add_argument(
        '--scenario',
        action='append',
        default=None,
        help='Only run named scenario(s) (only valid with --run)',
    )
    parser.add_argument(
        '--strict-rebuilt-sha',
        action='store_true',
        help='Also require rebuilt_so_sha256 to match fixture byte-for-byte in --check',
    )
    args = parser.parse_args()
    if args.scenario and not args.run:
        parser.error('--scenario is only allowed with --run')

    rows, meta = collect(
        rebuilt_so_arg=args.rebuilt_so,
        force_build=args.build,
        save_pngs=args.save_pngs,
        scenario_filter=args.scenario,
    )
    print(
        f'[dual-end] orig_so={meta["orig_so_sha256"]} pck={meta["pck_sha256"]} '
        f'rebuilt_so={meta["rebuilt_so_sha256"]} net={meta["net_interfaces"]}',
        flush=True,
    )

    if args.write:
        text = dump_jsonl(rows)
        OUT.write_text(text, encoding='utf-8')
        digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        print(f'[dual-end] wrote {OUT} ({len(rows)} rows, sha256={digest})', flush=True)
    elif args.check:
        check_fixture(rows, strict_rebuilt_sha=args.strict_rebuilt_sha)
    else:
        for row in rows:
            print(f"\n=== {row['scenario']} (matched={row['matched_count']}, divergences={row['divergence_count']}) ===")
            if row['divergences']:
                for d in row['divergences']:
                    print(f"  - {d['stage']}.{d['field']}: orig={d['orig_value']!r} | rebuilt={d['rebuilt_value']!r}")
            else:
                print('  (zero divergences)')


if __name__ == '__main__':
    main()
