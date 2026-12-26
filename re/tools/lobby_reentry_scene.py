#!/usr/bin/env python3
"""Observe Local lobby rows on exit and first re-entry in a loopback-only Godot pair."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from godot_pair import FILES, REPO_ROOT, isolated_home, pair

CASES = ("empty", "direct", "same", "switch")

SCENE = r"""extends SceneTree

# This sibling runs after the ordinary-priority game nodes, before the delete queue.
class Late:
    extends Node
    signal sampled
    func _process(_delta):
        sampled.emit()

var main
var box
var local_tab
var global_tab
var tx := PacketPeerUDP.new()
var scenario := OS.get_environment("GW2_CASE")
var old_id: int
var old_button: int
var zero: int
var late := Late.new()

func _initialize():
    run.call_deferred()

func press(command):
    for button in main.find_children("*", "GraphwarButton", true, false):
        if button.input_text == command and not button.disabled:
            button.emit_signal("pressed")
            return
    push_error("No active button for " + command)
    quit(2)

func announce(title, count, locked):
    # Both announcements come from the same bound socket. The sender is the Local key.
    var info = {
        "room_name": title, "game_state": "Setup", "current_player_count": count,
        "address": "[::1]:62031", "axis_mode": "EveryUnit", "locked": locked,
        "function_mode": "NormalFunction", "turn_mode": "SequentialTurns", "time_mode": "Timer1m",
    }
    if tx.put_packet(JSON.stringify(info).to_utf8_buffer()) != OK:
        push_error("Local announcement failed")
        quit(3)

func record(stage):
    var rows = []
    # Include hidden and queued children. Neither a label nor a visibility test is an identity.
    for row in box.get_children():
        var join = row.find_child("JoinButton", true, false)
        rows.append([str(row.get_instance_id()), str(join.get_instance_id()),
                     row.find_child("RoomName", true, false).text,
                     row.find_child("PlayerCount", true, false).text, join.disabled,
                     row.is_queued_for_deletion(), row.is_visible_in_tree()])
    print("ROW ", JSON.stringify([stage, Engine.get_process_frames() - zero,
        box.is_visible_in_tree(), local_tab.button_pressed, global_tab.button_pressed,
        is_instance_id_valid(old_id), is_instance_id_valid(old_button), rows]))

func on_exit(child):
    print("ROW ", JSON.stringify(["left", Engine.get_process_frames() - zero,
        str(child.get_instance_id())]))

func on_visibility():
    if not box.is_visible_in_tree():
        record("hide")
        return
    record("show")
    # Entering multiplayer opens the UDP receiver before making the list visible.
    # Inject here so the normal backend poll can see a packet in this same process pass.
    if scenario != "empty":
        announce("Fresh", 5, true)
    if scenario == "same" or scenario == "switch":
        press("show_local" if scenario == "same" else "show_global")
        record("tab")

func run():
    root.size = Vector2i(1920, 1080)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    box = main.find_child("GraphwarLanVBox", true, false)
    local_tab = main.find_child("ShowLocalButton", true, false)
    global_tab = main.find_child("ShowGlobalButton", true, false)
    late.process_priority = 1000
    root.add_child(late)
    if tx.bind(0, "::1") != OK or tx.set_dest_address("::1", 42968) != OK:
        quit(4)
        return
    for i in 8: await process_frame
    press("multiplayer")
    for i in 5: await process_frame
    press("show_local")
    for i in 3: await process_frame
    if not box.is_visible_in_tree() or box.get_child_count() != 0:
        quit(5)
        return
    announce("Seed", 1, false)
    for i in 30:
        await process_frame
        if box.get_child_count() == 1: break
    if box.get_child_count() != 1:
        push_error("Local announcement did not produce a unique row")
        quit(6)
        return
    old_id = box.get_child(0).get_instance_id()
    old_button = box.get_child(0).find_child("JoinButton", true, false).get_instance_id()
    box.visibility_changed.connect(on_visibility)
    box.child_exiting_tree.connect(on_exit)
    zero = Engine.get_process_frames()
    record("seed")
    press("exit_lan_lobby")
    record("exit_pressed")
    await late.sampled
    record("exit_late")
    await process_frame
    record("hidden_1")
    for i in 3: await process_frame
    record("hidden_4")
    press("multiplayer")
    record("open_pressed")
    await late.sampled
    record("first_late")
    await process_frame
    record("after_first")
    # Empty directory: deliver a delayed packet. Global: reveal the already sent Local packet.
    if scenario == "empty": announce("Fresh", 5, true)
    if scenario == "switch": press("show_local")
    await late.sampled
    record("second_late")
    await process_frame
    record("settled")
    box.visibility_changed.disconnect(on_visibility)
    box.child_exiting_tree.disconnect(on_exit)
    tx.close()
    main.queue_free()
    late.queue_free()
    for i in 6: await process_frame
    print("DONE")
    quit()
"""


def check(events, case, early=False):
    """Compare identities within one process. A changed title must actually reach the UI."""
    swap = case == "switch"
    reuse = not early and case in ("direct", "same")
    stages = ["seed", "exit_pressed", "hide", "exit_late"]
    if early:
        stages.append("left")
    stages += ["hidden_1", "hidden_4", "open_pressed", "show"]
    if case in ("same", "switch"):
        stages.append("tab")
    stages.append("first_late")
    if not early and not reuse:
        stages.append("left")
    stages += ["after_first", "second_late", "settled"]
    assert [e[0] for e in events] == stages, events
    by = {e[0]: e[1:] for e in events}
    old = by["seed"][-1][0][:2]
    new = by["settled"][-1][0][:2]
    assert all((a == b) == reuse for a, b in zip(old, new, strict=True)), (
        old,
        new,
        reuse,
    )

    def state(stage, frame, visible, row, *, queued=False, glob=False, signal=False):
        observed = by[stage]
        alive = row == "seed" or (row == "fresh" and reuse)
        assert observed[:-1] == [frame, visible, not glob, glob, alive, alive], (
            stage,
            observed,
        )
        items = observed[-1]
        if row is None:
            assert not items, (stage, items)
            return
        fields = (
            old + ["Seed", "  1  ", False]
            if row == "seed"
            else new + ["Fresh", "  5  ", True]
        )
        assert len(items) == 1 and items[0][:-1] == fields + [queued], (stage, items)
        # While a parent signal is firing, descendant visibility can still be changing.
        if not signal:
            assert items[0][-1] == visible, (stage, items)

    state("seed", 0, True, "seed")
    state("exit_pressed", 0, True, "seed")
    state("hide", 0, False, "seed", queued=early, signal=True)
    state("exit_late", 0, False, "seed", queued=early)
    retained = None if early else "seed"
    state("hidden_1", 1, False, retained)
    state("hidden_4", 4, False, retained)
    state("open_pressed", 4, False, retained)
    state("show", 4, True, retained, signal=True)
    if "tab" in by:
        state("tab", 4, True, retained, queued=swap, glob=swap, signal=True)
    populated = case in ("direct", "same")
    state(
        "first_late",
        4,
        True,
        "fresh" if populated else retained,
        queued=not populated,
        glob=swap,
    )
    if not reuse:
        assert by["left"] == [0 if early else 4, old[0]], by["left"]
    state("after_first", 5, True, "fresh" if populated else None, glob=swap)
    state("second_late", 5, True, "fresh")
    state("settled", 6, True, "fresh")
    return f"exit_queued={early} hidden={int(not early)} old_left={by.get('left', ['-'])[0]} reused={reuse}"


def run(home, program, script, case, trace):
    env = dict(isolated_home(home), GW2_CASE=case)
    env.pop("GW2_BROKER_URL", None)
    cmd = [
        *program,
        "--headless",
        "--disable-crash-handler",
        "--script",
        script,
        "--max-fps",
        "60",
        "--quit-after",
        "300",
        "--",
        "--broker-address=127.0.0.1:9",
        "--crash-report-address=127.0.0.1:9",
        "--logger-port=0",
    ]
    proc = subprocess.run(
        cmd,
        cwd=home,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=20,
    )
    lines = proc.stdout.splitlines()
    if (
        proc.returncode
        or "DONE" not in lines
        or any(s in proc.stdout for s in ("ERROR:", "panicked at", "leaked at exit"))
    ):
        raise RuntimeError(f"{home.name} exit={proc.returncode}\n{proc.stdout[-3800:]}")
    events = [json.loads(line[4:]) for line in lines if line.startswith("ROW ")]
    if trace:
        print(home.name, json.dumps(events, separators=(",", ":")), flush=True)
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--trace", action="store_true", help="print raw IDs, timing and UI state"
    )
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument(
        "--expect-early-free",
        action="store_true",
        help="negative control: require deletion on the exit frame in the rebuild only",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to keep scene checks enabled")
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        path = work / "lobby_reentry.gd"
        path.write_text(SCENE)
        digest = sha256((work / "client/libgw2_rebuild.so").read_bytes()).hexdigest()
        print("original", FILES["libgraphwarrust.so"], "rebuilt", digest, flush=True)
        for case in args.case or CASES:
            for side, program in (("original", original), ("rebuilt", rebuilt)):
                events = run(
                    work / (side + "-" + case), program, path, case, args.trace
                )
                try:
                    result = check(
                        events, case, early=side == "rebuilt" and args.expect_early_free
                    )
                except (AssertionError, IndexError, KeyError):
                    print(
                        side,
                        case,
                        "unexpected raw trace",
                        json.dumps(events),
                        file=sys.stderr,
                    )
                    raise
                print(side, case, result, flush=True)


if __name__ == "__main__":
    main()
