#!/usr/bin/env python3
"""Read room names from campaign recordings and the actual lobby row after leaving each level."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair

SCRIPT = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func press(parent, cmd):
    for button in parent.find_children("*", "GraphwarButton", true, false):
        if button.get("input_text") == cmd:
            button.emit_signal("pressed")
            return
    push_error("missing button " + cmd)

func run():
    var f = FileAccess.open("user://campaign.save", FileAccess.WRITE)
    f.store_string("level_20")
    f.close()
    root.size = Vector2i(1920, 1160)
    var main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    var key = OS.get_environment("LEVEL_KEY")
    var play = main.find_child("PlayScreen", true, false)
    var campaign = main.find_child("Campaign", true, false)
    var confirm = main.find_child("ConfirmPlayExitPopUp", true, false)
    for i in 6:
        await process_frame
    for cmd in ["campaign", key, "start_level"]:
        press(main, cmd)
        for i in 5:
            await process_frame
    for i in 240:
        if play.visible:
            break
        await process_frame
    if not play.visible:
        quit(2)
        return
    for i in 18:
        await process_frame
    press(play, "ask_exit_play")
    for i in 90:
        if confirm.is_visible_in_tree():
            break
        await process_frame
    if not confirm.is_visible_in_tree():
        quit(3)
        return
    press(confirm, "exit_play")
    for i in 240:
        if campaign.visible and not play.visible:
            break
        await process_frame
    if not campaign.visible or play.visible:
        quit(4)
        return
    press(campaign, "exit_campaign")
    for i in 6:
        await process_frame
    press(main, "replay")
    var box = main.find_child("ReplaysContainer", true, false)
    for i in 120:
        if box.get_child_count() > 0:
            break
        await process_frame
    if box.get_child_count() != 1:
        quit(5)
        return
    for i in 4:
        await process_frame
    var title = box.get_child(0).find_child("GameName", true, false)
    print("TITLE ", JSON.stringify([title.is_visible_in_tree(), title.text]))
    main.queue_free()
    for i in 5:
        await process_frame
    quit()
'''


def names(path):
    with gzip.open(path) as data:
        return [event["GameNameInfo"]["game_name"] for line in data
                if "GameNameInfo" in (event := json.loads(line)["event"])]


def recording(work, program, run, level):
    directory = work / f"{run}-{level}"
    env = isolated_home(directory)
    env["LEVEL_KEY"] = f"level_{level}"
    result = subprocess.run([*program, "--headless", "--disable-crash-handler", "--script",
                             work / "campaign_names.gd", "--max-fps", "60"],
                            cwd=directory, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=30)
    files = [p for p in directory.glob("**/replays/*") if p.name.isdecimal()]
    events = [names(p) for p in files]
    errors = [line for line in result.stdout.splitlines() if 'ERROR:' in line]
    polygon = 'ERROR: Invalid polygon data, triangulation failed.'
    if polygon in errors:
        print(run, level, errors.count(polygon), 'polygon diagnostics', flush=True)
    if result.returncode or any(error != polygon for error in errors):
        print(run, level, result.returncode, events, result.stdout[-900:], flush=True)
        raise ValueError(level)
    title, = [json.loads(line[6:]) for line in result.stdout.splitlines() if line.startswith("TITLE ")]
    row, = events
    return row, title


def corpus(replays):
    counts = Counter()
    files = [p for p in replays.iterdir() if p.name.isdecimal()]
    assert len(files) == 401, len(files)
    for path in files:
        titles = names(path)
        if any(t.startswith("Level ") for t in titles):
            assert titles == ["Graphwar Game", titles[-1], titles[-1]], path
            counts[titles[-1]] += 1
    assert set(counts) == {f"Level {i}" for i in range(21)} and sum(counts.values()) == 205, counts
    print("frozen names", sum(counts.values()), "levels", len(counts), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--baseline", action="store_true", help="expect the pre-fix first title")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--levels", type=int, choices=range(21), nargs="+", default=range(21))
    parser.add_argument("--replays", type=Path,
                        default=REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays")
    args = parser.parse_args()
    corpus(args.replays)
    if not args.levels or len(set(args.levels)) != len(args.levels):
        parser.error("expected unique levels")
    with pair(args.client) as (work, original, rebuilt):
        (work / "campaign_names.gd").write_text(SCRIPT)
        for level in args.levels:
            old = recording(work, original, "original", level)
            new = recording(work, rebuilt, "rebuilt", level)
            title = f"Level {level}"
            print(level, old, new, flush=True)
            assert old == (["Graphwar Game", title, title], [True, title]), old
            assert new == (([title]*3, [True, title]) if args.baseline else old), new
    print(len(args.levels), "levels checked")


if __name__ == "__main__":
    main()
