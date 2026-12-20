#!/usr/bin/env python3
"""Select one replay per clean Godot process and observe the first paused frame."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

from bit_exact_attrib import check_corpus
from godot_pair import REPO_ROOT, ROOT, pair
from replay_scene import LOBBY, CLOSE, SNAPSHOT, capture

SAMPLE = r'''    if rows.get_child_count() == 0:
        for i in 15: await process_frame
        if rows.get_child_count() == 0 and scene.find_child("ReplayLobby", true, false).is_visible_in_tree():
            print("ROW ", JSON.stringify(["no row"]))
            print("DONE")
            quit()
            return
    if rows.get_child_count() != 1:
        quit(4)
        return
    var row = rows.get_child(0).find_child("PlayReplayButton", true, false)
    print("ROW ", JSON.stringify([row.is_visible_in_tree(), row.disabled]))
    row.emit_signal("pressed")
    for i in 10:
        if i == 0 or i == 1 or i == 9:
            var pages := []
            for key in ["ReplayLobby", "PlayScreen", "ConnectingPopUp", "DisconnectedPopUp", "GameSetup", "EndGamePopUp", "MainMenu"]:
                if scene.find_child(key, true, false).is_visible_in_tree():
                    pages.append(key)
            print("ROW ", JSON.stringify([pages, AudioServer.is_bus_mute(0)]))
        await process_frame
    if play.is_visible_in_tree():
        var plane = play.find_child("GraphwarPlane", true, false)
        var drawer = plane.find_children("*", "EntityDrawer", true, false)[0]
        var sprites := [0, 0]
        for item in drawer.get_children():
            if item is Sprite2D:
                sprites[0] += 1
                sprites[1] += int(item.is_visible_in_tree())
        var timer = play.find_child("TimerLabel", true, false)
        var field = play.find_child("GraphwarFunctionInput", true, false)
        var fire = play.find_child("FireButton", true, false)
        var toggle = play.find_child("PlayPauseButton", true, false)
        var key = toggle.icon.resource_path.get_file().get_basename() if toggle.icon else ""
        print("ROW ", JSON.stringify([sprites, timer.text, field.text.sha256_text(), field.editable,
            fire.visible, fire.is_visible_in_tree(), fire.disabled, toggle.is_visible_in_tree(), key]))
'''


def corpus(snapshot):
    ledger = json.loads((ROOT / "fixtures/guardrails.json").read_text())
    assert check_corpus(ledger, snapshot) == 0
    names = sorted(f.name for f in snapshot.iterdir() if f.name.isdigit())
    assert len(names) == 401
    return names


def turn_texts(path):
    """Function texts from active soldiers at the first processed checkpoint."""
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if not rows:
        return {}
    stop = rows[-1]["tick"]
    for row in rows:
        event = row["event"]
        if event.get("GameStateInfo", {}).get("game_state") == "ExecutingResults":
            stop = min(stop, row["tick"])
        effect = event.get("EffectInfo", {})
        if effect.get("effect_type") == "ExplosionEffect":
            stop = min(stop, (effect["start_tick"] + 9) & 0xffffffff)
    current = None
    simultaneous = False
    turns, soldiers, functions = {}, set(), {}
    for row in rows:
        if row["tick"] > stop:
            break
        (kind, event), = row["event"].items()
        if kind == "TurnModeInfo":
            simultaneous = event["turn_mode"] == "SimultaneousTurns"
        elif kind == "SoldierInfo":
            soldiers.add(event["soldier_id"])
        elif kind == "TurnInfo":
            current = event["player_id"]
            if event["soldier_id"]:
                turns[current] = event["soldier_id"]
            else:
                turns.pop(current, None)
        elif kind == "FunctionInfo":
            functions[event["owner_id"]] = event["function"]
        elif kind == "EntityRemoved":
            entity = event["entity_id"]
            turns.pop(entity, None)
            soldiers.discard(entity)
            functions.pop(entity, None)
    eligible = turns.values() if simultaneous else [turns.get(current)]
    return {sid: hashlib.sha256(functions.get(sid, "").encode()).hexdigest()
            for sid in eligible if sid in soldiers}


def field_choices(path):
    return sorted(set(turn_texts(path).values()) or {hashlib.sha256(b"").hexdigest()})


def measure(work, program, side, path, choices):
    rows = capture(work, program, side, path)
    if rows == [["no row"]]:
        return rows
    assert len(rows) in (4, 5), (path.name, side, rows)
    assert rows[0] == [True, False] and rows[1] == [["ReplayLobby"], False], (path.name, side, rows)
    assert (len(rows) == 5) == ("PlayScreen" in rows[3][0]), (path.name, side, rows)
    if len(rows) == 5:
        # Spectators see the last owned soldier in the turn table's iteration order.
        # Require an eligible raw text independently on every run, even on the reference.
        field = rows[4][2]
        assert field in choices, (path.name, side, field, choices)
        rows[4][2] = choices
    return rows


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, action="append",
                        help="Rebuild path. Repeat for multiple builds (default: client).")
    parser.add_argument("--jobs", type=int, default=2, choices=range(1, 7))
    parser.add_argument("--case", action="append", help="Limit the check to a named file")
    args = parser.parse_args()
    names = corpus(SNAPSHOT)
    if args.case:
        assert set(args.case) <= set(names) and len(args.case) == len(set(args.case))
        names = sorted(args.case)
    clients = [p.resolve() for p in (args.client or [REPO_ROOT / "client"])]
    assert all((p / "libgw2_rebuild.so").is_file() for p in clients)
    assert len(set(clients)) == len(clients)
    with pair(clients[0]) as (work, original, rebuilt):
        (work / "buttons.gd").write_text(LOBBY + SAMPLE + CLOSE)
        sides = {"original": original}
        for i, path in enumerate(clients):
            print("build", i, path, flush=True)
            sides[f"build-{i}"] = [*rebuilt[:-1], path]

        def scan(case):
            choices = field_choices(SNAPSHOT / case)
            result = {}
            for side, program in sides.items():
                try:
                    result[side] = measure(work, program, side, SNAPSHOT / case, choices)
                except (AssertionError, SystemExit, subprocess.TimeoutExpired) as error:
                    result[side] = {"error": str(error)[:235]}
            return case, result

        counts, fields, errors, pairs = Counter(), Counter(), [], []
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for case, result in pool.map(scan, names):
                ref = result["original"]
                if any(isinstance(row, dict) or row != ref for row in result.values()):
                    print("Mismatch", case, result, flush=True)
                    errors.append(case)
                if isinstance(ref, list):
                    counts["no row" if len(ref) == 1 else "+".join(ref[3][0])] += 1
                    if len(ref) == 5:
                        fields[len(ref[4][2])] += 1
                pairs.append((case, ref))
                if len(pairs) % 25 == 0:
                    print(len(pairs), "checked,", len(errors), "differences", flush=True)
    assert names == [c for c, _ in pairs]
    summary = json.dumps(pairs, separators=(",", ":")).encode()
    print("Screens", dict(counts))
    print("Distinct eligible input texts", dict(sorted(fields.items())))
    print("Reference screens and eligible inputs", hashlib.sha256(summary).hexdigest())
    print(len(errors), "differences", errors[:20])
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
