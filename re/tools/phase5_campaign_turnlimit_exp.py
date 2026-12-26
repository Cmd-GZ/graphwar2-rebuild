#!/usr/bin/env python3
"""Phase 5 Experiment A: Campaign turn-limit exhaustion UI frame, server truth, and restart flow.

Executes BOTH:
1. Pinned Linux x86-64 Unicorn machine-code verification of `GraphwarGameStateManager`
   (`0x4759f0` / `0x4780c0`) on `level_7` (turn_limit=1) and `level_1` (turn_limit=5)
   exhausting their turn limits (`winner=1` / `Team2`, `phase=6` / `EndingGame`,
   `back = end + 300`, return to `Setup` at `back + 1`).
2. Live Xvfb OpenGL3 execution of the unmodified original Linux binary
   (`.reference/game/libgraphwarrust.so` + `.reference/game/Graphwar.pck` inside
   `.reference/godot/Godot_v4.7.2-stable_linux.x86_64`) across three controlled flows:
   - `level7_auto_restart`: `level_7` (`turn_limit=1`, save=`level_6`), miss with `sqrt(x)`,
     capture live rendered `EndGamePopUp` frame + node tree, wait for automatic ~5 s return
     to `Campaign`, verify save unchanged & `level_8` still hidden, then restart `level_7`.
   - `level7_exit_restart`: `level_7` (`turn_limit=1`, save=`level_6`), miss with a finite
     steep line (`±20*x`), click `EndGamePopUp`'s `LongPressButton` (`input_text="exit_play"`),
     verify immediate return to `Campaign` & save unchanged, then restart `level_7`.
   - `level1_multiturn_auto`: `level_1` (`turn_limit=5`, save=`level_0`), fire 5 misses
     (`sqrt(x)`), observe `TimerLabel` countdown `5 -> 4 -> 3 -> 2 -> 1 -> 0` and identical
     `EndGamePopUp` loss banner/target icon/buttons on turn 5, then auto-return to `Campaign`.

All temporary runtime directories and PNG captures live strictly under
`.agent-work/phase5-exp/` (never touching `.reference/replays/`).
"""
import argparse
import gc
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from campaign_cycle_oracle import TargetRoom  # noqa: E402
from linux_oracle import REPO_ROOT, ROOT, SHA256, jsonl  # noqa: E402
from xvfb_screen import screen_args  # noqa: E402

GAME_DIR = REPO_ROOT / '.reference/game'
GODOT_BIN = REPO_ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'
PCK_SHA256 = '24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a'
OUT = ROOT / 'fixtures/phase5_campaign_turnlimit_truth.jsonl'
WORK_BASE = REPO_ROOT / '.agent-work/phase5-exp'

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

func dump_popup():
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
                "face": face.texture.resource_path if (face and face.texture) else null,
                "hat": hat.texture.resource_path if (hat and hat.texture) else null,
            })
    var panel = popup.find_child("Panel", true, false)
    if panel:
        info["panel_rect"] = [panel.global_position.x, panel.global_position.y, panel.size.x, panel.size.y]
    return info

func inspect_rendered_popup(png_path):
    await RenderingServer.frame_post_draw
    var img = root.get_texture().get_image()
    if png_path != "":
        img.save_png(png_path)
    var panel = popup.find_child("Panel", true, false)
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
    # Count target bullseye and white text pixels inside the inner panel crop.
    var red_px := 0
    var blue_px := 0
    var white_px := 0
    var green_bg_px := 0
    for y in range(0, ph, 2):
        for x in range(0, pw, 2):
            var c = inner.get_pixel(x, y)
            if c.r > 0.8 and c.g < 0.2 and c.b < 0.2:
                red_px += 1
            elif c.b > 0.8 and c.r < 0.2 and c.g < 0.2:
                blue_px += 1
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
    }

func target_slope():
    var board = play.find_child("GraphwarPlane", true, false)
    var positions = []
    for spr in board.find_children("*", "Sprite2D", true, false):
        if spr.visible and spr.get_parent().is_class("EntityDrawer") and not positions.has(spr.position):
            positions.append(spr.position)
    assert(positions.size() == 2)
    var delta: Vector2 = positions[1] - positions[0]
    assert(abs(delta.x) > 0)
    return -delta.y / delta.x

func submit_expr(field, expr):
    field.text = expr
    field.emit_signal("text_changed", field.text)
    for i in 4:
        await process_frame
    field.emit_signal("text_submitted", field.text)

func run():
    cfg = JSON.parse_string(OS.get_environment("EXP_CFG"))
    var save_init = cfg["save_init"]
    var level = cfg["level"]
    var next_level = cfg["next_level"]
    var turns = int(cfg["turns"])
    var mode = cfg["mode"]
    var exit_mode = cfg["exit_mode"]
    var png_path = cfg["png_path"]

    var f = FileAccess.open(SAVE, FileAccess.WRITE)
    f.store_string(save_init)
    f.close()

    node = load("res://main.tscn").instantiate()
    root.add_child(node)
    play = node.find_child("PlayScreen", true, false)
    popup = node.find_child("EndGamePopUp", true, false)
    campaign = node.find_child("Campaign", true, false)
    for i in 8:
        await process_frame

    for key in ["campaign", level, "start_level"]:
        press(node, key)
        for i in 240:
            await process_frame
            if i >= 6 and (key != "start_level" or play.visible):
                break
    for i in 75:
        await process_frame

    var field = play.find_child("GraphwarFunctionInput", true, false)
    var timer_lbl = play.find_child("TimerLabel", true, false)
    var timer_seq = [timer_lbl.text]
    var last_expr = ""

    for t in range(turns):
        var expr = "sqrt(x)"
        if mode == "steep_miss":
            var slope = target_slope()
            expr = "-20*x" if slope >= 0.0 else "20*x"
        last_expr = expr
        var t_submit_ms := Time.get_ticks_msec()
        await submit_expr(field, expr)
        if t < turns - 1:
            # Wait for next turn: timer decrements and input becomes editable again.
            var prev_timer = timer_lbl.text
            for i in 600:
                await process_frame
                if timer_lbl.text != prev_timer and field.editable:
                    break
            for i in 6:
                await process_frame
            timer_seq.append(timer_lbl.text)
        else:
            var frames_to_popup = -1
            for i in 600:
                await process_frame
                if popup.visible:
                    frames_to_popup = i + 1
                    break
            var t_popup_ms := Time.get_ticks_msec()
            for i in 6:
                await process_frame
            timer_seq.append(timer_lbl.text)
            var popup_info = dump_popup()
            var render_info = await inspect_rendered_popup(png_path)
            if exit_mode == "manual_exit":
                press(popup, "exit_play")
            var t_exit_start_ms := Time.get_ticks_msec()
            var frames_to_campaign = -1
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
            var save_after = FileAccess.get_file_as_string(SAVE) if FileAccess.file_exists(SAVE) else null
            var next_btn = campaign.find_child(next_level, true, false)
            var after_return = {
                "play_visible": play.visible,
                "popup_visible": popup.visible,
                "campaign_visible": campaign.visible,
                "save_after": save_after,
                "next_level_visible": next_btn.visible if next_btn else null,
            }
            var restart_info = null
            if cfg["do_restart"]:
                for key in [level, "start_level"]:
                    press(node, key)
                    for i in 240:
                        await process_frame
                        if i >= 6 and (key != "start_level" or play.visible):
                            break
                for i in 75:
                    await process_frame
                restart_info = {
                    "play_visible": play.visible,
                    "popup_visible": popup.visible,
                    "campaign_visible": campaign.visible,
                    "timer_label": timer_lbl.text,
                    "input_retained": field.text == last_expr,
                    "input_editable": field.editable,
                }
            var result = {
                "display_server": DisplayServer.get_name(),
                "level": level,
                "save_init": save_init,
                "mode": mode,
                "exit_mode": exit_mode,
                "timer_sequence": timer_seq,
                "frames_to_popup": frames_to_popup,
                "frames_to_campaign": frames_to_campaign,
                "ms_from_submit": ms_from_submit,
                "ms_to_campaign": ms_to_campaign,
                "popup": popup_info,
                "render": render_info,
                "after_return": after_return,
                "restart": restart_info,
            }
            print("EXP_RESULT ", JSON.stringify(result))

    node.queue_free()
    for i in 5:
        await process_frame
    print("DONE")
    quit()
'''


def verify_original_assets():
    so_path = GAME_DIR / 'libgraphwarrust.so'
    pck_path = GAME_DIR / 'Graphwar.pck'
    so_hash = hashlib.sha256(so_path.read_bytes()).hexdigest()
    pck_hash = hashlib.sha256(pck_path.read_bytes()).hexdigest()
    assert so_hash == SHA256, f'libgraphwarrust.so sha256 mismatch: {so_hash}'
    assert pck_hash == PCK_SHA256, f'Graphwar.pck sha256 mismatch: {pck_hash}'
    assert GODOT_BIN.is_file(), f'missing Godot binary: {GODOT_BIN}'
    return so_hash, pck_hash


def run_unicorn_server_cases():
    """Run original Linux 0x4759f0/0x4780c0 on level_7 (1 turn) and level_1 (5 turns)."""
    out = []
    for case_id, level, funcs in [
        ('unicorn_level7_sqrt_loss', 7, ['sqrt(x)']),
        ('unicorn_level1_5miss_loss', 1, ['sqrt(x)'] * 5),
    ]:
        room = TargetRoom()
        rec = room.play(level, funcs)
        # Extract concise, bit-exact server turn-limit summary.
        final_check = rec['checks'][-1]
        # Find the settle step (first step entering phase 6 = EndingGame).
        end_step = next(s for s in rec['steps'] if s['after']['phase'] == 6)
        back_step = rec['steps'][-2]
        setup_step = rec['steps'][-1]
        assert back_step['after']['phase'] == 6
        assert setup_step['after']['phase'] == 1
        out.append({
            'kind': 'unicorn_server',
            'case': case_id,
            'binary_sha256': SHA256,
            'level': f'level_{level}',
            'turns_submitted': len(funcs),
            'expressions': funcs,
            'turn_counts_per_check': [c['count'] for c in rec['checks']],
            'at_limit_per_check': [c['at_limit'] for c in rec['checks']],
            'final_check': {
                'count': final_check['count'],
                'at_limit': final_check['at_limit'],
                'teams_alive': final_check['teams'],
                'winner_byte': final_check['winner'],
            },
            'ending_tick': end_step['tick'],
            'back_to_setup_tick': end_step['after']['back'],
            'ending_duration_ticks': setup_step['tick'] - end_step['tick'],
            'phase_at_back': back_step['after']['phase'],
            'phase_at_back_plus_1': setup_step['after']['phase'],
            'winner_at_ending': end_step['after']['winner'],
        })
        gc.collect()
    return out


def run_xvfb_case(game_dir: Path, script_path: Path, work_dir: Path, case_id: str, cfg: dict, save_png: bool):
    home = work_dir / f'home_{case_id}'
    for d in ('data', 'config', 'cache'):
        (home / d).mkdir(parents=True, exist_ok=True)
    png_path = str(work_dir / f'{case_id}_popup.png') if save_png else ''
    cfg_full = dict(cfg, png_path=png_path)
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    env.update({
        'HOME': str(home),
        'XDG_DATA_HOME': str(home / 'data'),
        'XDG_CONFIG_HOME': str(home / 'config'),
        'XDG_CACHE_HOME': str(home / 'cache'),
        'GODOT_SILENCE_ROOT_WARNING': '1',
        'GW2_BROKER_ADDR': 'off',
        'EXP_CFG': json.dumps(cfg_full),
        '__EGL_VENDOR_LIBRARY_FILENAMES': '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
        'LIBGLX_VENDOR_LIBRARY_NAME': 'mesa',
        'LIBGL_ALWAYS_SOFTWARE': '1',
        'GALLIUM_DRIVER': 'llvmpipe',
    })
    cmd = [
        'xvfb-run', '-a', '-s', ' '.join([*screen_args(), '-nolisten', 'tcp']),
        str(game_dir / 'Graphwar.x86_64'),
        '--main-pack', str(game_dir / 'Graphwar.pck'),
        '--rendering-driver', 'opengl3',
        '--resolution', '1920x1160',
        '--max-fps', '60',
        '--disable-crash-handler',
        '--script', str(script_path),
    ]
    proc = subprocess.run(cmd, cwd=game_dir, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=120)
    lines = proc.stdout.splitlines()
    result_lines = [l[len('EXP_RESULT '):] for l in lines if l.startswith('EXP_RESULT ')]
    if proc.returncode != 0 or 'DONE' not in lines or len(result_lines) != 1:
        raise RuntimeError(f'{case_id} failed (rc={proc.returncode}):\n' + proc.stdout[-2500:])
    raw = json.loads(result_lines[0])
    # Validate dynamic wall-clock timing bounds: the background server's 301-tick
    # (~5.017 s) EndingGame timer starts immediately on shot settlement, whereas
    # software llvmpipe popup rendering can lag behind under concurrent CPU load.
    # Therefore, check `ms_from_submit >= 4500` for auto-return (immune to render lag)
    # alongside sanity bounds on popup visibility and post-click exit latency.
    f_popup = raw['frames_to_popup']
    f_camp = raw['frames_to_campaign']
    ms_sub = raw['ms_from_submit']
    ms_camp = raw['ms_to_campaign']
    assert 1 <= f_popup <= 450, (case_id, 'frames_to_popup', f_popup)
    if cfg['exit_mode'] == 'auto':
        assert f_camp >= 1 and 4500 <= ms_sub <= 30000 and 0 < ms_camp <= 15000, (
            case_id, 'auto return timing', f_camp, ms_sub, ms_camp)
    else:
        assert 1 <= f_camp <= 60 and ms_camp <= 3000, (
            case_id, 'manual return timing', f_camp, ms_camp)
    popup = raw['popup']
    # OffsetLabel depends on random soldier y0 when expression is finite; only deterministic for sqrt(x).
    if cfg['mode'] != 'sqrt_dud':
        popup = dict(popup)
        popup['offset_label'] = '<finite_random_y0>'
    return {
        'kind': 'xvfb_original_client',
        'case': case_id,
        'binary_sha256': SHA256,
        'pck_sha256': PCK_SHA256,
        'display_server': raw['display_server'],
        'level': raw['level'],
        'save_init': raw['save_init'],
        'mode': raw['mode'],
        'exit_mode': raw['exit_mode'],
        'timer_sequence': raw['timer_sequence'],
        'popup': popup,
        'render': raw['render'],
        'after_return': raw['after_return'],
        'restart': raw['restart'],
    }, (f_popup, f_camp, ms_sub, ms_camp)


def collect(save_pngs: bool = False):
    verify_original_assets()
    rows = run_unicorn_server_cases()
    WORK_BASE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='campaign-turnlimit-') as tmp:
        work = Path(tmp).resolve()
        game_dir = work / 'game'
        game_dir.mkdir()
        shutil.copy(GODOT_BIN, game_dir / 'Graphwar.x86_64')
        shutil.copy(GAME_DIR / 'Graphwar.pck', game_dir / 'Graphwar.pck')
        shutil.copy(GAME_DIR / 'libgraphwarrust.so', game_dir / 'libgraphwarrust.so')
        script_path = work / 'exp.gd'
        script_path.write_text(GD_SCRIPT)

        png_dir = WORK_BASE / 'campaign_turnlimit_pngs'
        if save_pngs:
            png_dir.mkdir(parents=True, exist_ok=True)

        xvfb_cases = [
            ('xvfb_level7_auto_restart', {
                'save_init': 'level_6', 'level': 'level_7', 'next_level': 'level_8',
                'turns': 1, 'mode': 'sqrt_dud', 'exit_mode': 'auto', 'do_restart': True,
            }),
            ('xvfb_level7_exit_restart', {
                'save_init': 'level_6', 'level': 'level_7', 'next_level': 'level_8',
                'turns': 1, 'mode': 'steep_miss', 'exit_mode': 'manual_exit', 'do_restart': True,
            }),
            ('xvfb_level1_multiturn_auto', {
                'save_init': 'level_0', 'level': 'level_1', 'next_level': 'level_2',
                'turns': 5, 'mode': 'sqrt_dud', 'exit_mode': 'auto', 'do_restart': True,
            }),
        ]
        for cid, cfg in xvfb_cases:
            row, (fp, fc, msub, msc) = run_xvfb_case(game_dir, script_path, png_dir if save_pngs else work, cid, cfg, save_pngs)
            print(f'[exp-a] {cid}: frames_to_popup={fp}, frames_to_campaign={fc}, '
                  f'ms_from_submit={msub}, ms_to_campaign={msc}, timer={row["timer_sequence"]}, '
                  f'panel_sha={row["render"]["inner_crop_rgba_sha256"][:16]}...',
                  flush=True)
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true',
                      help='Run original binary experiments and verify against phase5_campaign_turnlimit_truth.jsonl')
    mode.add_argument('--write', action='store_true',
                      help='Run original binary experiments and write phase5_campaign_turnlimit_truth.jsonl')
    parser.add_argument('--save-pngs', action='store_true',
                        help='Also save captured popup PNGs under .agent-work/phase5-exp/campaign_turnlimit_pngs/')
    args = parser.parse_args()
    rows = collect(save_pngs=args.save_pngs)
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
