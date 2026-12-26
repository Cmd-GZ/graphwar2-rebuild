#!/usr/bin/env python3
"""Read both live GraphwarPlane obstacle textures via Godot's rendering backend.

A private Xvfb and one synthetic replay. The raw images stay in the temporary
pair directory, only dimensions, transforms, sampled alpha and digests leave it.
"""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import sys

# This line is unnecessary once installed alongside godot_pair.py.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "re/tools"))
from godot_pair import AUDIO_CLEANUP, GODOT, REPO_ROOT, isolated_home, pair

ENGINE = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
POINTS = ((360,390), (384,390), (680,230), (995,595), (999,599), (5,5), (0,0), (500,300))
STAGES = {
    "attach": "11000000",
    "open": "11000000",
    "add": "11100000",
    "carve": "01100000",
    "resize": "01100000",
    "mirror": "01111110",
    "restore": "01100110",
    "clear": "00000000",
    "refill": "00100000",
    "exit": "00100000",
    "reenter": "11000000",
}


def replay():
    def team(n):
        return {"TeamInfo": {"entity_id": 7, "team": "Team" + str(n)}}

    def circle(x, y, radius, action="Add"):
        return {action + "Obstacle": {"pos_x": x, "pos_y": y, "radius": radius}}

    # Every ExecutingResults is a pause point. Draw events precede the target
    # tick, so neither machine has to play or stop on an exact wall-clock frame.
    return [
        (100, {"GameNameInfo": {"game_name": "Synthetic obstacles"}}),
        (101, {"GameStateInfo": {"game_state": "Setup"}}),
        (102, {"NewConnection": {"connection_id": 42}}),
        (103, {"PlayerInfo": {"connection_id": 42, "player_id": 7}}),
        (104, {"NameInfo": {"entity_id": 7, "name": "Local"}}),
        (105, team(1)),
        (106, {"ClearObstacles": {}}),
        (107, circle(-7.0, 4.5, 1.5)),
        (110, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (115, circle(9.0, -3.5, 1.0)),
        (120, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (125, circle(-7.0, 4.5, 0.5, "Destroy")),
        (130, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (133, team(2)),
        (134, circle(24.75, 14.75, 0.75)),
        (135, circle(-24.75, -14.75, 0.75)),
        (140, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (144, team(1)),
        (145, circle(24.75, 14.75, 0.5, "Destroy")),
        (150, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (155, {"ClearObstacles": {}}),
        (160, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (165, circle(9.0, -3.5, 1.0)),
        (170, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (250, {"GameStateInfo": {"game_state": "EndingGame"}}),
    ]


def replay_bytes():
    return b"".join(json.dumps(dict(tick=t, event=e), separators=(",", ":")).encode() + b"\n"
                    for t, e in replay())


SCENE = r'''extends SceneTree
var main: Node
var play: Control
var board: Control
var rows: Node
var first_sprite: int
var first_texture: int
var first_plane: int
var points: Array

func _initialize():
    call_deferred("run")

func fail(what):
    push_error(what)
    quit(4)

func press(where, command):
    for node in where.find_children("*", "GraphwarButton", true, false):
        if node.input_text == command:
            node.emit_signal("pressed")
            return
    fail("Missing button " + command)

func settle(frames = 6):
    for i in frames:
        await process_frame
    await RenderingServer.frame_post_draw

func readback(stage: String, sprite: Sprite2D):
    var texture = sprite.texture
    if not texture is ImageTexture or sprite.get_parent() != board:
        fail("Expected direct ImageTexture child at " + stage)
        return
    var image = texture.get_image()
    if image == null or image.is_empty() or image.get_size() != Vector2i(1000, 600):
        fail("Missing or wrong-sized image at " + stage)
        return
    var raw = image.get_data()
    var file = FileAccess.open(OS.get_environment("GW2_RAW").path_join(stage + ".bin"), FileAccess.WRITE)
    if file == null:
        fail("Could not write " + stage)
        return
    file.store_buffer(raw)
    file.close()
    var samples := []
    for p in points:
        samples.append(roundi(image.get_pixel(int(p[0]), int(p[1])).a * 255.0))
    var t = sprite.transform
    # Keep every bit, including the signs of zeroes in the actual basis.
    var words = PackedFloat32Array([board.size.x, board.size.y,
        sprite.position.x, sprite.position.y, sprite.scale.x, sprite.scale.y,
        t.x.x, t.x.y, t.y.x, t.y.y, t.origin.x, t.origin.y])
    var item = {
        "stage": stage, "image": [image.get_width(), image.get_height(), image.get_format(),
            image.get_mipmap_count(), raw.size()],
        "texture": [texture.get_class(), texture.get_width(), texture.get_height()],
        "same": [first_plane == board.get_instance_id(), first_sprite == sprite.get_instance_id(),
            first_texture == texture.get_instance_id()],
        "transform": words.to_byte_array().hex_encode(), "alpha": samples,
        "flags": [sprite.centered, sprite.flip_h, sprite.flip_v, sprite.visible, sprite.z_index],
        "onscreen": sprite.is_visible_in_tree()
    }
    print("PLANE ", JSON.stringify(item))

func on_added(child):
    if child is Sprite2D and child.get_parent() == board:
        if first_sprite != 0:
            fail("Obstacle sprite recreated")
            return
        first_sprite = child.get_instance_id()
        first_texture = child.texture.get_instance_id()
        readback("attach", child)

func sample(stage: String):
    var children = board.find_children("*", "Sprite2D", false, false)
    if children.size() != 1 or not board.is_class("GraphwarPlane"):
        fail("Expected one direct obstacle sprite at " + stage)
        return
    if play.is_visible_in_tree() != (stage != "exit"):
        fail("Unexpected play screen at " + stage)
        return
    readback(stage, children[0])

func enter():
    if rows.get_child_count() != 1 or not main.find_child("ReplayLobby", true, false).is_visible_in_tree():
        fail("Expected exactly one synthetic replay")
        return
    rows.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    await settle(12)

func run():
    print("DRIVER ", JSON.stringify([DisplayServer.get_name(),
        RenderingServer.get_current_rendering_method(), RenderingServer.get_video_adapter_name()]))
    points = JSON.parse_string(OS.get_environment("GW2_POINTS"))
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1767225600") != OK:
        fail("Could not stage replay")
        return
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    play = main.find_child("PlayScreen", true, false)
    board = play.find_child("GraphwarPlane", true, false)
    rows = main.find_child("ReplaysContainer", true, false)
    first_plane = board.get_instance_id()
    await settle()
    press(main, "replay")
    for i in 120:
        await process_frame
        if rows.get_child_count() == 1:
            break
    await settle()
    if not board.find_children("*", "Sprite2D", false, false).is_empty():
        fail("Unexpected sprite in replay lobby")
        return
    node_added.connect(on_added)
    await enter()
    sample("open")
    for stage in ["add", "carve", "resize", "mirror", "restore", "clear", "refill"]:
        if stage == "resize":
            root.size = Vector2i(1560, 960)
            await settle(12)
        else:
            press(play, "⏭")
            await settle()
        sample(stage)
    press(play, "ask_exit_play")
    await settle()
    sample("exit")
    await enter()
    sample("reenter")
    node_added.disconnect(on_added)
    press(play, "ask_exit_play")
    await settle()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


def need(condition, *detail):
    if not condition:
        raise ValueError(detail)


def observe(home, program, script, display, mesa, recording):
    env = isolated_home(home)
    env.update(mesa, DISPLAY=display, LP_NUM_THREADS="3", GW2_POINTS=json.dumps(POINTS),
               GW2_RAW=str(home), GW2_REPLAY=str(recording))
    for key in ("WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
        env.pop(key, None)
    cmd = [*program, "--display-driver", "x11", "--rendering-method", "gl_compatibility",
           "--windowed", "--resolution", "1200x800", "--audio-driver", "Dummy",
           "--disable-crash-handler", "--max-fps", "45", "--script", script, "--",
           "--broker-address=127.0.0.1:9", "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    p = subprocess.run(cmd, cwd=home, env=env, text=True, timeout=75,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = p.stdout.splitlines()
    if p.returncode or "DONE" not in lines or any(x in p.stdout for x in
            ("ERROR:", "SCRIPT ERROR", "panicked at", "leaked at exit")):
        raise RuntimeError(f"{home.name} exit={p.returncode}\n{p.stdout[-8000:]}")
    driver, = [json.loads(line[7:]) for line in lines if line.startswith("DRIVER ")]
    need(driver[0].lower() == "x11" and driver[1] == "gl_compatibility"
         and "llvmpipe" in driver[2].lower(), home.name, "renderer", driver)
    metadata = [json.loads(line[6:]) for line in lines if line.startswith("PLANE ")]
    need([row["stage"] for row in metadata] == list(STAGES), home.name, "sequence", metadata)
    raw = {key: (home / (key + ".bin")).read_bytes() for key in STAGES}
    for row in metadata:
        row["sha256"] = sha256(raw[row["stage"]]).hexdigest()
    return driver, {row["stage"]: row for row in metadata}, raw


def inspect(rows, raw):
    need(list(rows) == list(raw) == list(STAGES), "missing or reordered sample")
    for stage, expected in STAGES.items():
        row = rows[stage]
        data = raw[stage]
        need(row["stage"] == stage and row["same"] == [True] * 3, stage, "identity", row)
        need(row["texture"] == ["ImageTexture", 1000, 600], stage, "texture", row)
        width, height, fmt, mipmaps, length = row["image"]
        need((width, height, mipmaps, length) == (1000, 600, 0, len(data)), stage, row)
        stride = {1: 2, 5: 4}.get(fmt)
        need(stride and length == stride * 600_000, stage, "unexpected readback format", row)
        need(row["sha256"] == sha256(data).hexdigest(), stage, "bad digest")
        alphas = [data[(y * 1000 + x + 1) * stride - 1] for x, y in POINTS]
        need(alphas == row["alpha"] == [int(bit) * 255 for bit in expected], stage, alphas, row)
        need(row["flags"] == [True, False, False, True, 0], stage, "sprite defaults", row)
        if stage != "attach":
            need(row["onscreen"] == (stage != "exit"), stage, "visibility", row)
        w, h, x, y, sx, sy, xx, xy, yx, yy, tx, ty = struct.unpack("<12f", bytes.fromhex(row["transform"]))
        if stage == "attach":
            need((x, y, sx, sy, xx, xy, yx, yy, tx, ty) == (0, 0, 1, 1, 1, 0, 0, 1, 0, 0),
                 stage, "initial transform", row)
        elif stage not in ("open", "exit"):
            k, = struct.unpack("<f", struct.pack("<f", w / 1000))
            horizontal = -k if stage == "mirror" else k
            need(w > 0 and h > 0 and (x, y, sx, sy, xx, xy, yx, yy, tx, ty) ==
                 (w/2, h/2, horizontal, -k, horizontal, 0, 0, -k, w/2, h/2),
                 stage, "unexpected transform", (w, h, x, y, sx, sy, xx, xy, yx, yy, tx, ty))
    need(rows["resize"]["transform"][:8] != rows["carve"]["transform"][:8], "resize did not occur")
    for a, b in [("attach", "open"), ("carve", "resize"), ("refill", "exit"), ("open", "reenter")]:
        need(raw[a] == raw[b], a, b, "expected identical image")
    need(not any(raw["clear"]), "clear left residual pixels")
    need(len({row["sha256"] for row in rows.values()}) == 7, "expected seven distinct textures")


def compare(ref, actual):
    driver, rows, raw = ref
    need(actual[0] == driver, "renderer changed", driver, actual[0])
    for key in STAGES:
        a, b = raw[key], actual[2][key]
        if a != b:
            offset = next((i for i, (v, w) in enumerate(zip(a, b)) if v != w), min(len(a), len(b)))
            raise ValueError((key, "first different byte", offset, rows[key], actual[1][key]))
        need(rows[key] == actual[1][key], key, "metadata", rows[key], actual[1][key])
    inspect(rows, raw)
    inspect(actual[1], actual[2])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    import frame_capture as capture
    from self_audit_live import find_free_display_num

    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        need(sha256(GODOT.read_bytes()).hexdigest() == ENGINE, "expected pinned Godot 4.7.2")
        recording = work / "synthetic.gz"
        recording.write_bytes(gzip.compress(replay_bytes(), mtime=0))
        script = work / "obstacles.gd"
        script.write_text(SCENE, encoding="utf-8")
        xvfb, display, env, log = capture.start_xvfb(find_free_display_num(192, 240), work / "display.log")
        try:
            need(capture.wait_display(display, dict(env, DISPLAY=display)), "Xvfb did not start")
            ref = observe(work / "original", original, script, display, capture.MESA_ENV, recording)
            print("original", json.dumps(ref[0]), "synthetic jsonl", sha256(replay_bytes()).hexdigest())
            for row in ref[1].values():
                print(json.dumps(row, separators=(",", ":")), flush=True)
            actual = observe(work / "rebuild", rebuilt, script, display, capture.MESA_ENV, recording)
        finally:
            capture.kill_proc(xvfb)
            log.close()
        compare(ref, actual)
        print(f"{len(STAGES)} paired texture readbacks, {sum(map(len, ref[2].values())):,} bytes per side,"
              " sprite and texture identity, transforms and sampled alpha matched")


if __name__ == "__main__":
    main()
