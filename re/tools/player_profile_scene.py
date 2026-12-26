#!/usr/bin/env python3
"""Check player-page key events, avatar previews and profile saves on Linux.

Run in a private loopback-only network namespace with an imported Godot client.
The two children use separate disposable profiles. The ad holder is a stub and
purchase state changes are injected directly into the root node.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

import godot_pair


SCENE = r'''extends SceneTree

class FakeAdHolder extends Control:
    signal ad_loaded
    var ad_size := Vector2i.ZERO
    func create_ad_view(): pass
    func destroy_ad_view(): pass

const PROFILE := "user://player.config"
var scene
var field: LineEdit
var changes := []
var step := ""

func _initialize():
    start.call_deferred()

func put(text):
    var f = FileAccess.open(PROFILE, FileAccess.WRITE)
    if f == null:
        push_error("Cannot write test profile: " + str(FileAccess.get_open_error()))
        quit(1)
        return
    f.store_string(text)
    f.close()
    if disk() != text:
        push_error("Failed to seed test profile")
        quit(1)

func disk():
    return FileAccess.get_file_as_string(PROFILE)

func record(tag):
    print("PAGE ", JSON.stringify([tag, field.text, field.has_focus(), field.is_editing(), disk(), changes]))
    changes.clear()

func changed(text):
    changes.append([step, text, disk()])

func button(cmd):
    for node in scene.find_children("*", "GraphwarButton", true, false):
        if node.input_text == cmd:
            return node
    push_error("Missing button " + cmd)
    quit(2)

func click(cmd):
    step = cmd
    button(cmd).emit_signal("pressed")
    record(cmd + "-now")
    await process_frame
    await process_frame
    record(cmd + "-later")

func key(label, code, u):
    step = label
    for press in [true, false]:
        var event := InputEventKey.new()
        event.physical_keycode = code
        event.keycode = code
        event.key_label = code
        event.unicode = u
        event.pressed = press
        root.push_input(event, true)
        record(label + ("-down" if press else "-up"))
    await process_frame
    await process_frame
    record(label + "-later")

func backgrounds(label, skin):
    var texture = button(skin).icon
    if texture == null:
        push_error("Missing texture for " + skin)
        quit(3)
        return
    var nodes = scene.find_children("SkinBackgroundButton", "GraphwarButton", true, false)
    var matches := 0
    for node in nodes:
        matches += int(node.icon == texture)
    print("PAGE ", JSON.stringify([label, nodes.size(), matches]))

func start():
    # Refuse to seed user:// if the parent did not create a disposable profile.
    var home := OS.get_environment("GW2_PROFILE_HOME")
    var path := ProjectSettings.globalize_path(PROFILE).simplify_path()
    if (home.is_empty() or home != OS.get_environment("HOME")
            or not path.begins_with(home + "/DATA/") or FileAccess.file_exists(PROFILE)):
        push_error("Expected a fresh profile below the isolated XDG data directory")
        quit(4)
        return
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    if original != (OS.get_environment("GW2_PROFILE_SIDE") == "original"):
        push_error("Unexpected project for player-page probe")
        quit(4)
        return
    if mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    put("name: 初始\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n")
    scene = load("res://main.tscn" if original else "res://scenes/main.tscn").instantiate()
    scene.get_node("Ad_holder").set_script(FakeAdHolder)
    root.add_child(scene)
    await process_frame
    await process_frame
    field = scene.find_child("PlayerNameLineEdit", true, false)
    var showcase = scene.find_child("PlayerShowcase", true, false)
    if (not field or not showcase or field.text != "初始" or field.max_length != 12
            or not field.text_changed.is_connected(Callable(showcase, "on_text_change"))):
        push_error("Incorrect name field, initial profile or signal binding")
        quit(6)
        return
    # Observe the file from the same signal, after PlayerShowcase's listener.
    field.text_changed.connect(changed)
    await click("player_settings")
    if not field.is_visible_in_tree():
        push_error("Player name field is hidden")
        quit(7)
        return
    backgrounds("boot", "yellow")
    field.grab_focus()
    if not field.is_editing():
        field.edit()
    field.caret_column = field.text.length()
    record("focus")
    put("before-key")
    await key("latin", KEY_A, 97)
    await key("unicode", KEY_UNKNOWN, 0x03a9)
    await key("backspace", KEY_BACKSPACE, 0)
    put("before-programmatic")
    field.text = "12345678901"
    field.caret_column = 11
    await process_frame
    record("set-text")
    await key("twelfth", KEY_B, 98)
    put("before-rejected")
    await key("thirteenth", KEY_C, 99)
    await key("enter", KEY_ENTER, 0)
    field.release_focus()
    record("unfocus")
    await click("pink")
    backgrounds("pink", "pink")
    await click("cat_eyes")
    await click("crown")
    put("before-repeat")
    await click("crown")
    put("before-lock")
    scene.call("purchase_pending")
    record("pending")
    await click("green")
    backgrounds("preview", "green")
    field.grab_focus()
    if not field.is_editing():
        field.edit()
    field.select_all()
    await key("preview-edit", KEY_X, 120)
    put("before-confirm")
    scene.call("purchase_confirmed")
    record("confirmed")
    await click("exit_player_settings")
    if field.is_visible_in_tree():
        push_error("Player page did not close")
        quit(7)
        return
    await click("player_settings")
    if not field.is_visible_in_tree():
        push_error("Player page did not reopen")
        quit(7)
        return
    await click("blue_eyes")
    await finish_audio(scene, active_generators(scene))
''' + godot_pair.AUDIO_CLEANUP


def profile(name, skin="yellow", face="regular_eyes", hat="soldier_helmet"):
    return f"name: {name}\nskin: {skin}\nface: {face}\nhat: {hat}\nmuted: false\n"


def expected():
    """Player-page expectations. Compare focus and editing separately."""
    rows = []

    def record(tag, text, disk, change=None):
        signals = [[change, text, disk]] if change else []
        rows.append([tag, text, disk, signals])

    def click(cmd, text, disk):
        record(cmd + "-now", text, disk)
        record(cmd + "-later", text, disk)

    def insert(key, text, before):
        record(key + "-down", text, before)
        record(key + "-up", text, before)
        record(key + "-later", text, profile(text), key)

    click("player_settings", "初始", profile("初始"))
    rows.append(["boot", 42, 42])
    record("focus", "初始", profile("初始"))
    insert("latin", "初始a", "before-key")
    insert("unicode", "初始aΩ", profile("初始a"))
    record("backspace-down", "初始a", profile("初始a"), "backspace")
    for suffix in ("up", "later"):
        record("backspace-" + suffix, "初始a", profile("初始a"))
    record("set-text", "12345678901", "before-programmatic")
    full = "12345678901b"
    insert("twelfth", full, "before-programmatic")
    for key in ("thirteenth", "enter"):
        for suffix in ("down", "up", "later"):
            record(key + "-" + suffix, full, "before-rejected")
    record("unfocus", full, "before-rejected")
    click("pink", full, profile(full, "pink"))
    rows.append(["pink", 42, 42])
    click("cat_eyes", full, profile(full, "pink", "cat_eyes"))
    for _ in range(2):
        click("crown", full, profile(full, "pink", "cat_eyes", "crown"))
    record("pending", full, "before-lock")
    click("green", full, "before-lock")
    rows.append(["preview", 42, 42])
    insert("preview-edit", "x", "before-lock")
    record("confirmed", "x", "before-confirm")
    click("exit_player_settings", "x", "before-confirm")
    click("player_settings", "x", "before-confirm")
    click("blue_eyes", "x", profile("x", "green", "blue_eyes", "crown"))
    return rows


def check(label, rows):
    wanted = expected()
    if len(rows) != 47 or len(wanted) != 47:
        raise ValueError(f"{label}: expected 47 samples, got {len(rows)} (specification {len(wanted)})")
    for i, (row, want) in enumerate(zip(rows, wanted, strict=True)):
        where = f"{label} sample {i} ({want[0]})"
        if not isinstance(row, list):
            raise ValueError(f"{where}: invalid sample {row!r}")
        if len(want) == 3:
            actual = row
        else:
            if len(row) != 6 or not all(type(flag) is bool for flag in row[2:4]):
                raise ValueError(f"{where}: malformed editor sample {row!r}")
            typing = want[0].startswith(("latin-", "unicode-", "backspace-", "twelfth-",
                                         "thirteenth-", "preview-edit-"))
            if (typing or want[0] in ("focus", "set-text")) and row[2:4] != [True, True]:
                raise ValueError(f"{where}: expected a focused, editing LineEdit, got {row[2:4]}")
            if want[0] == "unfocus" and row[2:4] != [False, False]:
                raise ValueError(f"{where}: release_focus failed, got {row[2:4]}")
            actual = row[:2] + row[4:]
        if actual != want:
            raise ValueError(f"{where}: expected {want!r}, got {actual!r}")


def run(work, program, label):
    home = work / (label + "-profile-home")
    env = godot_pair.isolated_home(home)
    runtime = home / "runtime"
    runtime.mkdir(mode=0o700)
    env.update(XDG_RUNTIME_DIR=str(runtime), XDG_STATE_HOME=str(home / "STATE"),
               TMPDIR=str(home), GW2_PROFILE_HOME=str(home), GW2_PROFILE_SIDE=label)
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", work / "profile.gd",
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    try:
        proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", timeout=30)
    except subprocess.TimeoutExpired as exc:
        tail = (exc.stdout or b"")[-1200:].decode("utf-8", "replace")
        raise RuntimeError(f"{label}: Godot timed out after {exc.timeout}s\n{tail}") from exc
    lines = proc.stdout.splitlines()
    error = next((line for line in lines if "ERROR:" in line or "panicked at" in line), "")
    if proc.returncode or lines.count("DONE") != 1 or error:
        raise RuntimeError(f"{label}: Godot status {proc.returncode}, DONE={lines.count('DONE')} {error}\n"
                           + proc.stdout[-2400:])
    try:
        rows = [json.loads(line[5:]) for line in lines if line.startswith("PAGE ")]
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label}: invalid PAGE record: {exc}") from exc
    check(label, rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=godot_pair.REPO_ROOT / "client",
                        help="imported project directory with libgw2_rebuild.so")
    parser.add_argument("--godot", type=Path, default=godot_pair.GODOT,
                        help="Linux Godot executable for both runs")
    args = parser.parse_args()
    if not args.godot.is_file() or not os.access(args.godot, os.X_OK):
        parser.error(f"--godot must be an executable file: {args.godot}")
    for name in ("project.godot", "libgw2_rebuild.so", ".godot/extension_list.cfg"):
        if not (args.client / name).is_file():
            parser.error(f"--client needs an imported project, missing {args.client / name}")
    # pair copies the selected engine next to the original PCK and uses it for the client too.
    godot_pair.GODOT = args.godot.resolve()
    with godot_pair.pair(args.client, snapshot_client=True) as (work, original, client):
        (work / "profile.gd").write_text(SCENE, encoding="utf-8")
        lib = client[-1] / "libgw2_rebuild.so"
        print("Snapshot libgw2_rebuild.so SHA-256", sha256(lib.read_bytes()).hexdigest(), flush=True)
        reference = run(work, original, "original")
        rebuilt = run(work, client, "client")
        for i, (left, right) in enumerate(zip(reference, rebuilt, strict=True)):
            if left != right:
                raise ValueError(f"sample {i} differs: original {left!r}, client {right!r}")
        print("Matched 47 player-page samples including 44 editor/profile records and 3 × 42 icons.")


if __name__ == "__main__":
    main()
