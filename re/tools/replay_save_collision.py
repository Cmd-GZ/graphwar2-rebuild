#!/usr/bin/env python3
"""Compare actual Linux replay files and menu rows across two wall-clock save times."""

import argparse
import json
import subprocess
import zlib
from copy import deepcopy
from pathlib import Path

from campaign_scene import TARGET_SLOPE
from godot_pair import AUDIO_CLEANUP, MOUSE_CLICK, isolated_home, pair
from remote_output_scene import COMMON, ROOM_SETUP

MODES = ("same", "early", "split", "next", "exit", "exit_split", "lost", "lost_split")
DELAY_MS = 350

if COMMON.count('    call_deferred("run")') != 1:
    raise RuntimeError("expected one deferred scene startup")
START = COMMON.replace('    call_deferred("run")', r'''    var home = OS.get_environment("HOME")
    if home.is_empty() or not ProjectSettings.globalize_path("user://").begins_with(home + "/"):
        quit(6)
        return
    call_deferred("run")''')

BASE = START + MOUSE_CLICK + r'''
# Use natural second boundaries without changing the game clock.
func align(after):
    while true:
        var now = Time.get_unix_time_from_system()
        if int(now) > after and now - floor(now) < 0.1:
            return
        await process_frame

func second():
    return int(Time.get_unix_time_from_system())

func snapshot():
    var path = "user://replays/"
    var files = {}
    if DirAccess.dir_exists_absolute(path):
        for label in DirAccess.get_files_at(path):
            files[label] = FileAccess.get_file_as_bytes(path + label).hex_encode()
    return files

func visible(name):
    return main.find_child(name, true, false).is_visible_in_tree()

'''

ROOM = BASE + ROOM_SETUP + r'''    await process_frame
    var mode = OS.get_environment("GW2_TIME")
    var result = main.find_child("EndGamePopUp", true, false)
    var button = result.find_child("LongPressButton", true, false)
    var frames = []
    var previous = snapshot()
    if not previous.is_empty():
        quit(5)
        return
    var first_second = -1
    var seen_at = 0
    for i in 2:
        var row = {"action":"end"}
        if i == 1 and mode.begins_with("exit"):
            row.action = "exit"
        elif i == 1 and mode.begins_with("lost"):
            row.action = "lost"
        elif i == 1:
            send(peer, [{"GameStateInfo":{"game_state":"Setup"}}])
            while not setup.is_visible_in_tree():
                await process_frame
        if i == 0 or mode == "next" or mode.ends_with("_split"):
            await align(first_second)
        if row.action == "end":
            row.open_start = second()
            var batch = [{"GameNameInfo":{"game_name":("first_round" if i == 0 else "next")}},
                         {"GameStateInfo":{"game_state":"WaitingForFunctions"}}]
            if i == 0:
                batch.append({"ClearObstacles":{}})
            send(peer, batch)
            while not visible("PlayScreen") or result.is_visible_in_tree() or setup.is_visible_in_tree():
                await process_frame
            row.open_end = second()
            if (mode == "early" and i == 0) or (mode == "split" and i == 1):
                await align(row.open_end)
        else:
            while Time.get_ticks_msec() - seen_at < int(OS.get_environment("GW2_DELAY")):
                await process_frame
            row.delay_ms = Time.get_ticks_msec() - seen_at
            row.button = [button.input_text, button.is_visible_in_tree(), button.disabled]
        row.start = second()
        if row.action == "exit":
            row.mouse = mouse(button)
        elif row.action == "lost":
            send(peer, [{"ConnectionRemoved":{"connection_id":10,"reason":"local finish"}}])
        else:
            send(peer, [{"GameStateInfo":{"game_state":"EndingGame"}}])
        while true:
            await process_frame
            var files = snapshot()
            if files != previous:
                row.stop = second()
                row.files = files
                row.result = result.is_visible_in_tree()
                row.disconnected = visible("DisconnectedPopUp")
                frames.append(row)
                previous = files
                if i == 0:
                    first_second = row.stop
                    seen_at = Time.get_ticks_msec()
                break
    print("CAP ", JSON.stringify(frames))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


CAMPAIGN = BASE + "var play\n" + TARGET_SLOPE + r'''
func run():
    root.size = Vector2i(1920, 1160)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    play = main.find_child("PlayScreen", true, false)
    var result = main.find_child("EndGamePopUp", true, false)
    var button = result.find_child("LongPressButton", true, false)
    for i in 6:
        await process_frame
    for key in ["campaign", "level_0", "start_level"]:
        press(key)
        for i in 5:
            await process_frame
    while not play.is_visible_in_tree():
        await process_frame
    for i in 75:
        await process_frame
    var field = play.find_child("GraphwarFunctionInput", true, false)
    field.text = "%.7f*x" % target_slope()
    field.emit_signal("text_changed", field.text)
    for i in 5:
        await process_frame
    var row = {"before":snapshot(), "input":field.text}
    var phase = float(OS.get_environment("GW2_PHASE"))
    while fposmod(Time.get_unix_time_from_system() - phase, 1.0) > 0.05:
        await process_frame
    field.emit_signal("text_submitted", field.text)
    while not result.is_visible_in_tree():
        await process_frame
    row.result_time = int(Time.get_unix_time_from_system() * 1000.0)
    row.first = snapshot()
    row.title = result.find_child("SelfVictoryLabel", true, false).text
    var seen = Time.get_ticks_msec()
    var delay = int(OS.get_environment("GW2_DELAY"))
    while Time.get_ticks_msec() - seen < delay:
        await process_frame
    row.delay_ms = Time.get_ticks_msec() - seen
    row.button = [button.input_text, button.is_visible_in_tree(), button.disabled]
    row.start = second()
    if delay > 0:
        row.mouse = mouse(button)
    while not visible("Campaign") or play.is_visible_in_tree():
        await process_frame
    row.stop = second()
    row.second = snapshot()
    row.progress = FileAccess.get_file_as_string("user://campaign.save")
    print("CAP ", JSON.stringify(row))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

MENU = START + r'''
func run():
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    for i in 8:
        await process_frame
    press("replay")
    var box = main.find_child("ReplaysContainer", true, false)
    for i in 12:
        await process_frame
    var rows = []
    for node in box.get_children():
        rows.append([node.find_child("GameName", true, false).text, node.is_visible_in_tree()])
    print("CAP ", JSON.stringify([main.find_child("ReplayLobby", true, false).is_visible_in_tree(), rows]))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


def capture(home, program, env, script):
    cmd = [*program, "--headless", "--language", "en", "--disable-crash-handler", "--script", str(script), "--max-fps", "60",
           "--", "--broker-address=127.0.0.1:9", "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    run = subprocess.run(cmd, cwd=home, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         timeout=32)
    log = run.stdout
    if run.returncode or "ERROR:" in log or "panicked at" in log or "DONE" not in log:
        raise RuntimeError(f"{home.name} {script.name} status={run.returncode} {log[-1220:]}")
    (data,) = [json.loads(line[4:]) for line in log.splitlines() if line.startswith("CAP ")]
    return data


def disk(home):
    found = [path for path in home.rglob("replays/*") if path.is_file()]
    assert len(found) == len({p.name for p in found})
    return {p.name: p.read_bytes().hex() for p in found}


def observe(work, program, role, mode):
    home = work / f"{role}-{mode}"
    env = dict(isolated_home(home), GW2_TIME=mode, GW2_DELAY=str(DELAY_MS))
    frames = capture(home, program, env, work / "room.gd")
    return frames, *restart(home, program, env, work)


def restart(home, program, env, work):
    saved = disk(home)
    lobby = capture(home, program, env, work / "menu.gd")
    assert disk(home) == saved
    return saved, lobby


def state(name):
    return {"GameStateInfo": {"game_state": name}}


def title(name):
    return {"GameNameInfo": {"game_name": name}}


FIRST = [state("Connecting"), state("Setup"), title("test"), title("first_round"),
         state("WaitingForFunctions"), {"ClearObstacles": {}}, state("EndingGame")]
SECOND = {"end": [title("next"), state("WaitingForFunctions"), state("EndingGame")],
          "exit": [], "lost": [state("Disconnected")]}


def records(blob):
    decoder = zlib.decompressobj(31)
    data = decoder.decompress(blob) + decoder.flush()
    assert decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail
    assert not data or data.endswith(b"\n")
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines()]
    for row in rows:
        assert row.keys() == {"tick", "event"} and type(row["tick"]) is int and 0 <= row["tick"] < 2**32
    return rows


def contents(blob):
    return [r["event"] for r in records(blob)]


def check(mode, frames, saved, lobby):
    first, second = frames
    action = mode.split("_")[0] if mode.startswith(("exit", "lost")) else "end"
    assert mode in MODES and (first["action"], second["action"]) == ("end", action)
    separate = int(mode in ("split", "next") or mode.endswith("_split"))
    t = first["start"]
    assert first["open_start"] == first["open_end"] == t - int(mode == "early")
    assert first["result"] and not first["disconnected"]
    assert first["stop"] == t and second["start"] == second["stop"] == t + separate
    if action == "end":
        assert second["open_start"] == second["open_end"] == t + int(mode == "next")
        assert second["result"] and not second["disconnected"]
    else:
        assert second["delay_ms"] >= DELAY_MS
        assert second["button"] == ["exit_play", True, False]
        if action == "exit":
            verify_click(second["mouse"])
            assert not second["result"]
        else:
            assert second["disconnected"]
    name, last = str(t), str(t + separate)
    assert set(first["files"]) == {name}
    assert set(saved) == {name, last} and second["files"] == saved
    if separate:
        assert saved[name] == first["files"][name]
    a, b = bytes.fromhex(first["files"][name]), bytes.fromhex(saved[last])
    assert contents(a) == FIRST and contents(b) == SECOND[action]
    assert len(a) > len(b) and (action != "exit" or len(b) == 20)
    rows = (["next"] if action == "end" else []) + (["first_round"] if separate else [])
    assert lobby == [True, [[name, True] for name in rows]], lobby
    return action, separate, rows


def verify_click(trace):
    assert trace["visible"] and not trace["disabled"] and trace["inside"]
    assert trace["center_hit"] and trace["input"] == [True, False] and trace["pressed"] == 1


def check_campaign(delay, row, saved, lobby):
    """Classify by observed seconds, independently of the requested wait."""
    assert not row["before"] and row["title"] == "YOU WON" and row["progress"] == "level_0"
    assert row["input"].endswith("*x") and row["button"] == ["exit_play", True, False]
    assert row["second"] == saved and row["delay_ms"] >= delay
    [(name, first)] = row["first"].items()
    events = contents(bytes.fromhex(first))
    states = [e["GameStateInfo"]["game_state"] for e in events if "GameStateInfo" in e]
    assert states == ["Connecting", "Setup", "WaitingForFunctions", "CalculatingResults",
                      "SynchronizingResults", "ExecutingResults", "EndingGame"], states
    assert events[-1] == state("EndingGame") and title("Level 0") in events
    for item in ("FunctionFire", "FunctionActive", "FunctionPoints"):
        assert sum(item in e for e in events) == 1, item
    start, stop = row["start"], row["stop"]
    t = int(name)
    assert name == str(t) and 0 < t <= row["result_time"] // 1000 <= start <= stop
    if not delay:
        assert "mouse" not in row and start < stop and saved == row["first"]
        result = "auto"
    else:
        verify_click(row["mouse"])
        # A click spanning a boundary is never evidence for one particular second.
        [stamp] = [key for key in saved if saved[key] != row["first"].get(key)]
        assert stamp == str(int(stamp)) and start <= int(stamp) <= stop and set(saved) == {name, stamp}
        last = bytes.fromhex(saved[stamp])
        assert len(last) == 20 and contents(last) == []
        if stamp != name:
            assert saved[name] == first
        result = "same" if t == start else "later"
        if start != stop:
            result = "boundary"
    retained = saved.get(name) == first
    assert lobby == [True, [["Level 0", True]] if retained else []], lobby
    return result, len(events), retained


def campaign(work, program, role):
    observed = []
    for delay, want in [(DELAY_MS, "same"), (1220, "later"), (0, "auto")]:
        # Different random maps yield different flight times. Vary launch time only.
        for attempt in range(16):
            phase = (3 + 37 * attempt) % 100 / 100
            home = work / f"{role}-campaign-{delay}-{attempt}"
            env = dict(isolated_home(home), GW2_PHASE=str(phase), GW2_DELAY=str(delay))
            row = capture(home, program, env, work / "campaign.gd")
            saved, lobby = restart(home, program, env, work)
            result, count, kept = check_campaign(delay, row, saved, lobby)
            print(role, "campaign", delay, row["delay_ms"], "ms", result, count,
                  "events", len(saved), "files", "retained", kept,
                  "result_ms", row["result_time"] % 1000, flush=True)
            if result == want:
                observed.append((result, kept))
                break
        else:
            raise AssertionError(f"{role}: no unambiguous {want} observation")
    return observed


def reject_changes(test, data, edits):
    for edit in edits:
        altered = deepcopy(data)
        edit(*altered)
        try:
            test(*altered)
        except AssertionError:
            continue
        raise AssertionError(f"accepted a modified save trace from line {edit.__code__.co_firstlineno}")
    return len(edits)


def check_room_changes(mode, data):
    edits = [
        lambda rows, *_: rows[0].update(open_end=rows[0]["open_end"] + 1),
        lambda rows, *_: rows[0].update(result=False),
        lambda rows, *_: rows[1].update(stop=rows[1]["stop"] + 1),
        lambda rows, *_: rows[1].update(files={}),
        lambda rows, saved, _: saved.clear(),
        lambda rows, saved, lobby: lobby[1].append(["unexpected", True]),
    ]
    if mode.startswith(("lost", "exit")):
        edits.append(lambda rows, *_: rows[1].update(delay_ms=DELAY_MS - 1))
    if mode.startswith("exit"):
        edits.append(lambda rows, *_: rows[1]["mouse"].update(pressed=0))
    elif mode.startswith("lost"):
        edits.append(lambda rows, *_: rows[1].update(disconnected=False))
    else:
        edits.append(lambda rows, *_: rows[1].update(open_start=rows[1]["open_start"] - 1))
    return reject_changes(lambda *args: check(mode, *args), data, edits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", required=True, type=Path, action="append")
    parser.add_argument("--negative", action="store_true", help="Reject mutations of the original room traces.")
    parser.add_argument("--campaign", action="store_true", help="Also play the first campaign level to a win.")
    args = parser.parse_args()
    clients = [path.resolve(strict=True) for path in args.client]
    if not __debug__ or len(set(clients)) != len(clients):
        parser.error("enable assertions and provide distinct clients")
    reference = {}
    rejected = 0
    for i, client in enumerate(clients):
        with pair(client, snapshot_client=True) as (work, original, rebuilt):
            (work / "room.gd").write_text(ROOM)
            (work / "menu.gd").write_text(MENU)
            print("checking", client.name, flush=True)
            if args.campaign:
                (work / "campaign.gd").write_text(CAMPAIGN)
                if i == 0:
                    expected = campaign(work, original, "original")
                got = campaign(work, rebuilt, "rebuilt")
                assert got == expected, (client.name, got, expected)
            for mode in MODES:
                if i == 0:
                    data = observe(work, original, "original", mode)
                    reference[mode] = check(mode, *data)
                    if args.negative:
                        rejected += check_room_changes(mode, data)
                    print("original", mode, reference[mode], flush=True)
                data = observe(work, rebuilt, "rebuilt", mode)
                current = check(mode, *data)
                assert current == reference[mode], (mode, current, reference[mode])
                print(client.name, mode, reference[mode], flush=True)
    if args.negative:
        assert rejected == 60
        print("rejected", rejected, "modified room traces")
    print(len(reference), "room modes matched across", len(clients), "rebuilds")


if __name__ == "__main__":
    main()
