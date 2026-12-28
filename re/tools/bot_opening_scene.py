#!/usr/bin/env python3
"""Play one local bot turn, reopen a second room and compare both observed ID paths."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
from itertools import zip_longest
import json
from pathlib import Path
import subprocess
import tempfile

from bot_replay_order import compare_rooms, digest, project, typed_wire
from godot_pair import REPO_ROOT, pair
from id_lifetime_analysis import require
from id_lifetime_cases import CHACHA_PIN, MID, SEED_B
from id_lifetime_evidence import room_replays, validate_capture, validate_result
from id_lifetime_probe import DEFAULT_CLIENT, run_single_process
from room_opening_scene import notifications, opening


OUT = REPO_ROOT / "re/fixtures/bot_opening_truth.jsonl"
CONFIG = dict(MID, play_wait_frames=972, later_wait_frames=5)
CASES = (1, 2, 3, 4)
TURN = "<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event"
WORKERS = (TURN + "::{closure#2}", TURN + "::{closure#0}::{closure#0}")


def inputs(case: int) -> tuple[str, ...]:
    require(case in CASES, "unknown search case")
    return tuple(f"{case + 256 * i:064x}" for i in range(15))


def worker_entry(so: Path) -> int:
    """Debug names the search closure. Optimized builds inline it into the worker trampoline."""
    names = subprocess.check_output(["nm", "-C", "--defined-only", str(so)], text=True).splitlines()
    # The older injected launcher nested the worker inside a second closure.
    trampolines = {
        "<std::thread::lifecycle::spawn_unchecked<" + worker +
        ", ()>::{closure#1} as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}": worker
        for worker in WORKERS
    }
    entries, shims = [], []
    for line in names:
        pc, kind, name = line.split(maxsplit=2)
        if kind != "t":
            continue
        if name in trampolines:
            shims.append((int(pc, 16), trampolines[name]))
        if name in WORKERS:
            entries.append((int(pc, 16), name))
    require(len(shims) == 1, "missing or ambiguous search trampoline")
    [(shim, worker)] = shims
    require(len(entries) <= 1, "ambiguous search worker")
    if entries:
        [(entry, name)] = entries
        require(name == worker, "worker and trampoline disagree")
        return entry
    return shim


def configuration(case: int, popup: bool) -> dict:
    require(not popup or case == 4, "only the two-kill case reaches ending")
    if case == 4:
        return dict(CONFIG, first_exit_screen="EndGamePopUp" if popup else "GameSetup")
    return dict(CONFIG, wait_for_bot_handoff=True)


def play(stage: Path, client: Path, target: str, case: int, wire_only: bool, *, popup=False) -> dict:
    entry = 0x438780 if target == "original" else worker_entry(client / "libgw2_rebuild.so")
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        result = run_single_process(target, configuration(case, popup), Path(tmp), client,
                                    stage=stage, wire_only=wire_only,
                                    pin_hash=SEED_B, pin_chacha=CHACHA_PIN, bot_test=(entry, inputs(case)))
        paths = sorted(p for p in Path(tmp).rglob("replays/*") if p.is_file())
        saves = []
        for path, saved in zip(paths, result["replays"], strict=True):
            require(path.name == saved["file"], "unexpected replay filename")
            with gzip.open(path) as stream:
                rows = list(map(json.loads, stream))
            require(len(rows) == saved["num_events"], "unexpected replay length")
            saved["deaths"] = [(life["entity_id"], row["tick"]) for row in rows
                               if (life := row["event"].get("LifeInfo")) and not life["alive"]]
            if case == 4 and rows:
                wire = typed_wire(result["trace"]["wire_frames"], len(saves) + 1)
                saves.append(project(rows, wire))
        if case == 4:
            result["recordings"] = saves
        return result


def check_saves(events, saves, exit_screen=None):
    """A late echo may be recorded even on the same tick as the local notification."""
    states = [v["game_state"] for k, v in events if k == "GameStateInfo"]
    popup = exit_screen == "EndGamePopUp"
    if popup:
        require(states[-1:] == ["EndingGame"], "missed the end popup")
    elif exit_screen == "GameSetup":
        require(states[-2:] == ["EndingGame", "Setup"], "missing return to setup")
    else:
        require(exit_screen is None and "EndingGame" not in states, "unexpected match end")
    rooms = room_replays(saves, "search", allow_empty=popup)
    require(len(rooms) == 2 and len(saves) == 2 + int(popup) and
            (not popup or not saves[1]["num_events"]), "unexpected save order")
    pending = {v["entity_id"]: v["tick"] for k, v in events if k == "LifeQueuedDeath"}
    recorded = rooms[0]["deaths"]
    require({i for i, _ in recorded} == pending.keys() and not rooms[1]["deaths"], "wrong replay deaths")
    for entity, due in pending.items():
        ticks = [t for i, t in recorded if i == entity]
        require(1 <= len(ticks) <= 2 and ticks[0] == due and ticks[-1] >= due,
                f"{entity}: scheduled at {due}, recorded at {ticks}")
    return rooms


def shot(events: list) -> dict:
    """Compare the shot's relative timing, including when deaths and effects are due."""
    def values(tag):
        return [v for k, v in events if k == tag]

    active, = values("FunctionActive")
    fire, = values("FunctionFire")
    points, = values("FunctionPoints")
    submitted, corrected = [v for v in values("FunctionInfo") if v["function"]]
    owner = active["owner_id"]
    require(owner == fire["soldier_id"] == submitted["owner_id"] == corrected["owner_id"] ==
            points["owner_id"] == values("TurnInfo")[0]["soldier_id"], "inconsistent shooter")
    require(submitted["function"] == corrected["function"] and submitted["corrected_function"] is None
            and corrected["corrected_function"], "expected a committed function")
    tick = active["active_tick"]
    offsets = dict(FunctionActive="active_tick", LifeQueuedDeath="tick", EffectInfo="start_tick")
    relative = [[k, dict(v, **{offsets[k]: v[offsets[k]] - tick}) if k in offsets else v] for k, v in events]
    hits = [v["entity_id"] for v in values("LifeQueuedDeath")]
    require(hits == [v["entity_id"] for v in values("LifeInfo") if not v["alive"]], "unsettled shot")
    effects = values("EffectInfo")
    require([v["effect_type"] for v in effects] == ["DeathEffect"] * len(hits) + ["ExplosionEffect"],
            "expected deaths and a single explosion")
    return dict(notifications=len(relative), sha256=digest(relative), shooter=owner,
                function=corrected["function"], corrected=corrected["corrected_function"],
                endpoints=points, deaths=hits, effects=[e["effect_id"] for e in effects])


def check_handoff(events):
    # Do not accept two identical but truncated captures as a full first turn.
    states = [v["game_state"] for k, v in events if k == "GameStateInfo"]
    turns = [v["player_id"] for k, v in events if k == "TurnInfo"]
    require(states[-2:] == ["ExecutingResults", "WaitingForFunctions"] and
            len(turns) == 2 and turns[0] != turns[1], "missing post-shot handoff")


def summarize(result: dict, case: int, wire_only: bool = False, *, popup=False) -> dict:
    cfg = configuration(case, popup)
    require(result["driver_cfg"] == cfg and result["pin_hash"] == SEED_B and
            result["pin_chacha"] == CHACHA_PIN, "wrong room configuration")
    validate = validate_capture if wire_only else validate_result
    validate(result, search_inputs=inputs(case))
    trace = result["trace"]
    expected = Counter((role, kind) for role in ("server#1", "server#2") for kind in ("hash16", "chacha32"))
    require(Counter((e["role"], e["kind"]) for e in trace["entropy"]) == expected,
            "different server inputs")
    phases = [e for e in trace["lifecycle"] if e["kind"] == "phase_mark"]
    screen = cfg.get("first_exit_screen")
    markers = [e["tag"] for e in phases if "_exit_from_" in e["tag"]]
    require(markers == ([f"m1_exit_from_{screen}"] if screen else []), "wrong exit screen")
    span = [e["seq"] for e in phases if e["tag"] in ("m1_start_pressed", "m1_before_exit")]
    require(len(span) == 2 and all(span[0] < e["seq"] < span[1] for e in trace["lifecycle"]
                                   if e["role"] == "search"), "search outside the first turn")
    frames = trace["wire_frames"]
    events = notifications(frames, 1)
    if cfg.get("wait_for_bot_handoff"):
        check_handoff(events)
    first = shot(events)
    second = opening(frames, 2, CONFIG["soldiers"])
    soldiers = [list(dict.fromkeys(v["soldier_id"] for k, v in notifications(frames, i)
                                   if k == "SoldierInfo")) for i in (1, 2)]
    saves = check_saves(events, result["replays"], screen)
    require([s["soldiers"] for s in saves] == soldiers, "wrong recorded roster")
    require([e["id"] for e in saves[0]["effects"]] == first["effects"] and not saves[1]["effects"],
            "wrong recorded effects")
    row = dict(case=case, search_inputs=len(inputs(case)), first=first, second=second,
               next_soldier=soldiers[1][0])
    if not wire_only:
        analysis = result["analysis"]
        a, b = [analysis["per_server"][role] for role in ("server#1", "server#2")]
        require([a["soldiers"], b["soldiers"]] == soldiers and
                a["effect_hit"] + a["effect_explosion"] == first["effects"], "ID and packet disagreement")
        row["allocations"] = dict(sha256=digest(analysis["allocation_order"]), final=analysis["counter_final"],
                                  hit=a["effect_hit"], explosion=a["effect_explosion"],
                                  removal=a["effect_remove_death"])
    return row


def check_popup(stage, client, target, late, row, wire_only):
    """Trigger the play-exit command during the end popup, before the room returns to setup."""
    run = play(stage, client, target, 4, wire_only, popup=True)
    result = summarize(run, 4, wire_only, popup=True)
    events = notifications(late["trace"]["wire_frames"], 1)
    require(events[-1] == ["GameStateInfo", {"game_state": "Setup"}], "expected a final setup")
    require(result == dict(row, first=shot(events[:-1])), "different shot, ID stream or next room")
    print(target, "setup and popup exit replay sizes (events)",
          [[s["num_events"] for s in r["replays"]] for r in (late, run)], flush=True)
    return run["recordings"]


def check_pair(expected, observed, original, rebuilt):
    """Report the actual interleaving before the temporary traces disappear."""
    if expected == observed:
        return
    detail = ""
    if "allocations" in expected and expected["allocations"] != observed.get("allocations"):
        analyses = original["analysis"], rebuilt["analysis"]
        accepts = [[row["actual_accept_id"] for row in a["accept_resub_intervals"]] for a in analyses]
        orders = (a["allocation_order"] for a in analyses)
        first = next((pair for pair in zip_longest(*orders) if pair[0] != pair[1]), None)
        detail = f"accept ids {accepts}, first allocation difference {first}, "
    raise ValueError(f"case {expected['case']}: {detail}original {expected}, rebuilt {observed}")


def check_observations(truth: str, encoded: str) -> None:
    """Retain exact fixture matching and show the first differing field."""
    if truth == encoded:
        return
    pos = next((i for i, (a, b) in enumerate(zip(truth, encoded)) if a != b),
               min(len(truth), len(encoded)))
    line = encoded.count("\n", 0, pos) + 1
    window = slice(max(pos - 44, 0), pos + 56)
    raise ValueError(f"observations differ from the reference on row {line} at offset {pos}: "
                     f"expected {truth[window]!r}, observed {encoded[window]!r}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    ap.add_argument("--wire-only", action="store_true", help="Optimized rebuild with inlined allocation sites")
    ap.add_argument("--ending-only", action="store_true", help="Check just case 4 at both exits")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true", help="Update observations after comparing both builds")
    args = ap.parse_args()
    if not __debug__:
        ap.error("the reference reader needs assertions")
    if args.write and args.ending_only:
        ap.error("cannot update the fixture with a partial run")
    if args.write and args.wire_only:
        ap.error("use a debug build to update all fields")
    rows = []
    with pair(args.client, snapshot_client=True) as (stage, _, client):
        for case in ((4,) if args.ending_only else CASES):
            reference = play(stage, client[-1], "original", case, False)
            ref = summarize(reference, case)
            run = play(stage, client[-1], "rebuilt", case, args.wire_only)
            rebuilt = summarize(run, case, args.wire_only)
            expected = dict(ref)
            if args.wire_only:
                del expected["allocations"]
            check_pair(expected, rebuilt, reference, run)
            rows.append(ref)
            print(case, ref["first"]["function"], "hit", ref["first"]["deaths"],
                  "next soldier", ref["next_soldier"],
                  "reference accept ids",
                  [v["actual_accept_id"] for v in reference["analysis"]["accept_resub_intervals"]],
                  "reference allocation digest", ref["allocations"]["sha256"],
                  "deaths in replay", [r["replays"][0]["deaths"] for r in (reference, run)], flush=True)
            if case == 4:
                original_popup = check_popup(stage, client[-1], "original", reference, ref, False)
                rebuilt_popup = check_popup(stage, client[-1], "rebuilt", run, rebuilt, args.wire_only)
                compare_rooms([reference["recordings"], original_popup, run["recordings"], rebuilt_popup])
    encoded = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    if args.write:
        OUT.write_text(encoded)
    else:
        truth = OUT.read_text()
        if args.ending_only:
            truth = "".join(r for r in truth.splitlines(keepends=True) if json.loads(r)["case"] == 4)
        check_observations(truth, encoded)
    scope = "server notifications" if args.wire_only else "server notifications and allocation order"
    runs = "search" if len(rows) == 1 else "searches"
    print(f"{len(rows)} paired {runs} matched for {scope}")


if __name__ == "__main__":
    main()
