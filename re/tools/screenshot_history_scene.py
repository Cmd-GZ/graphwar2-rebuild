#!/usr/bin/env python3
"""Capture two screenshots in a paused replay and check the first frame after each notice."""

import argparse
import json
from pathlib import Path
import re

from replay_export_scene import frames, find_free_display_num, capture_environment, capture_command
from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_screen_scene import recording
from replay_start_scene import REPLAY_READY, trace_selection


SCENE = (
    REPLAY_READY.replace("1920, 1160", "768, 464")
    + r"""
    if OS.get_system_dir(OS.SYSTEM_DIR_PICTURES) != OS.get_environment("HOME") + "/Pictures":
        quit(7)
        return
    button.emit_signal("pressed")
    for i in 5:
        await process_frame
    var play = main.find_child("PlayScreen", true, false)
    var lines = play.find_child("ViewFunctionsLabel", true, false)
    var pause = play.find_child("PlayPauseButton", true, false)
    var timer = play.find_child("TimerLabel", true, false)
    var rows = []
    for mode in ["all", "recent"]:
        press("toggle_view_functions")
        for i in 3:
            await process_frame
        var prior = lines.get_parsed_text()
        var tick = timer.text
        press("save_screenshot")
        var start = Time.get_ticks_usec()
        var prev = start
        var prev_start = start
        var log = []
        var last = prior
        var stable = 0
        while Time.get_ticks_usec() - start < 6000000:
            await process_frame
            if pause.icon.resource_path != "res://play_option.svg" or timer.text != tick:
                quit(9)
                return
            var text = lines.get_parsed_text()
            var now = Time.get_ticks_usec()
            if text != last:
                log.append([prev_start-start, prev-start, now-start, text])
                last = text
            if log.size() >= 2:
                stable += 1
                if stable >= 6:
                    break
            prev_start = prev
            prev = now
        rows.append([mode, prior, log, stable])
    print("NOTICE ", JSON.stringify(rows))
    await finish_audio(main, active_generators(main))
"""
    + AUDIO_CLEANUP
)


def inspect(home, rows, old):
    paths = []
    for row, mode in zip(rows, ("all", "recent"), strict=True):
        key, prior, changes, stable = row
        assert mode == key and stable == 6, row
        expected = "Pilot: dy/dx = x+3\n" if mode == "all" else ""
        assert prior.replace("\u200b", "") == expected, row
        (_, a, b, notice), (c, prev, d, final) = changes
        # The last unsuccessful expiry check precedes the last unchanged
        # observation. Bound that check by the start of its process frame.
        assert 0 <= a <= b <= c <= prev <= d and c - b <= 3000000 <= d - a, row
        assert notice.endswith("\n") and "\n" not in notice[:-1], row
        path = Path(notice[:-1])
        assert path.parent == home / "Pictures" / "Graphwar", row
        assert re.fullmatch(r"graphwar_[0-9]+\.png", path.name), row
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        paths.append(path)
        assert final == ("" if old else prior), (mode, "history after save", prior, final)
        print(home.name, mode, "expiry bracket (us)", c - b, d - a, "restored", prior == final)
    assert len(set(paths)) == 2
    assert set(paths) == set(paths[0].parent.iterdir())


def run(home, program, script, display, old=False):
    go = home / "go"
    env = capture_environment(home, display)
    env.update(GW2_GO=str(go), GW2_REPLAY=str(recording(home)))
    cmd = capture_command(program, script, (768, 464))
    _, log, code = trace_selection(home, cmd, env, go, None)
    if code or "ERROR:" in log or "panicked at" in log or "NOTICE " not in log:
        raise RuntimeError(f"{home.name} {code}: {log[-1200:]}")
    (rows,) = [json.loads(line[7:]) for line in log.splitlines() if line.startswith("NOTICE ")]
    inspect(home, rows, old)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    p.add_argument(
        "--previous", action="store_true", help="Require an empty label after expiry in All mode"
    )
    args = p.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "notice.gd"
        script.write_text(SCENE, encoding="utf-8")
        xvfb, display, env, log = frames.start_xvfb(
            find_free_display_num(192, 240), work / "display.log"
        )
        try:
            if not frames.wait_display(display, env):
                raise RuntimeError("Private Xvfb did not start.")
            run(work / "original", original, script, display)
            run(work / "rebuilt", rebuilt, script, display, args.previous)
        finally:
            frames.kill_proc(xvfb)
            log.close()


if __name__ == "__main__":
    main()
