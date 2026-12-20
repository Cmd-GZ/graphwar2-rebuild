#!/usr/bin/env python3
"""Compare opening notifications across the supplied Linux library and a local development or player build."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from godot_pair import pair
from id_lifetime_cases import MID, SEED_A, SEED_B, SEED_C, CHACHA_PIN
from id_lifetime_probe import DEFAULT_CLIENT, REPO_ROOT, run_single_process
from id_lifetime_analysis import require
from id_lifetime_evidence import validate_result

OUT = REPO_ROOT / "re/fixtures/room_opening_truth.jsonl"


# These are public test inputs to a local match. The client profile, bot names
# and wall clock are left free. Do not select a seed based on who moves first.
def scenarios():
    for key, seed in (("A", SEED_A), ("C", SEED_C), ("B", SEED_B)):
        yield key, seed, CHACHA_PIN, MID
    yield "sim", SEED_A, CHACHA_PIN, dict(MID, turn_mode="sim")
    yield "one", SEED_B, CHACHA_PIN, dict(MID, soldiers=1)
    yield "three", SEED_C, CHACHA_PIN, dict(MID, soldiers=3)
    yield "other", SEED_B, "0" * 63 + "1", MID
    yield "extra", "1234567890abcdef" * 2, "ab" * 32, MID


def notifications(frames: list[dict], index: int) -> list:
    """Keep the order of one server's notifications, excluding periodic replies."""
    events = []
    logical_conn = None
    for frame in frames:
        if frame["dir"] != "tx" or frame["role"] != f"server#{index}":
            continue
        obj = json.loads(frame["raw"])
        require(isinstance(obj, dict) and len(obj) == 1, "invalid server frame")
        tag, v = next(iter(obj.items()))
        require(isinstance(v, dict), f"unexpected payload for {tag}")
        if tag == "TickReply":
            continue
        if tag == "NewConnection":
            require(logical_conn is None, "expected one local connection")
            logical_conn = v["connection_id"]
        if "connection_id" in v:
            require(logical_conn is not None and v["connection_id"] == logical_conn, "unexpected peer")
            v["connection_id"] = "local"
        if tag == "NameInfo":
            del v["name"]
        elif tag == "GameNameInfo":
            del v["game_name"]
        elif tag == "EndOfTurnInfo":
            del v["end_of_turn_tick"]
        events.append([tag, v])
    require(logical_conn is not None and events[0][0] == "NewConnection", "no handshake")
    return events


def opening(frames: list[dict], index: int, soldiers: int) -> dict:
    """Include the initial creation batch and the full resynchronization batch."""
    events = notifications(frames, index)
    indexed = defaultdict(list)
    for tag, v in events:
        indexed[tag].append(v)
    require(any(s["game_state"] == "WaitingForFunctions" for s in indexed["GameStateInfo"]), "no opening")
    require(indexed["AddObstacle"] and indexed["TurnInfo"] and not indexed["FunctionFire"],
            "expected a generated level before the first shot")
    n = 2 * soldiers
    require(len(indexed["PosInfo"]) == 2 * n and len(indexed["PlayerInfo"]) == 4,
            "opening or resynchronization incomplete")
    soldiers_created = {s["soldier_id"]: s["player_id"] for s in indexed["SoldierInfo"]}
    deployed = [v["entity_id"] for v in indexed["PosInfo"][:n]]
    require(len(set(deployed)) == n and set(deployed) <= soldiers_created.keys(), "incomplete roster")
    for v in indexed["TurnInfo"]:
        require(soldiers_created[v["soldier_id"]] == v["player_id"], "turn without owner")
    require(Counter(s["entity_id"] for s in indexed["PosInfo"]) == Counter(deployed * 2),
            "incomplete position resend")
    positions = [[p["entity_id"], p["pos_x"], p["pos_y"], p["radius"]] for p in indexed["PosInfo"]]
    require(Counter(map(tuple, positions)) == Counter(map(tuple, positions[:n] * 2)),
            "position changed during synchronization")
    encoded = json.dumps(events, separators=(",", ":"), sort_keys=True).encode()
    return dict(room=index, notifications=len(events), sha256=hashlib.sha256(encoded).hexdigest(),
                obstacles=len(indexed["AddObstacle"]), placement=deployed, positions=positions[:n],
                removed=[v["entity_id"] for v in indexed["EntityRemoved"]],
                turns=[[v["player_id"], v["soldier_id"]] for v in indexed["TurnInfo"]])


def compare_rooms(expected: list[dict], actual: list[dict]) -> dict:
    """Separate a changed notification sequence from actual per-soldier differences."""
    counts = Counter()
    for left, right in zip(expected, actual, strict=True):
        require((left["case"], left["room"]) == (right["case"], right["room"]), "wrong pairing")
        counts["rooms"] += 1
        counts["obstacle_counts"] += left["obstacles"] != right["obstacles"]
        counts["notification_sequence"] += left["sha256"] != right["sha256"]
        counts["placement_sequence"] += left["placement"] != right["placement"]
        counts["turns"] += left["turns"] != right["turns"]
        if len(left["turns"]) == len(right["turns"]) == 1:
            counts["sequential"] += 1
            counts["first_player"] += left["turns"][0][0] != right["turns"][0][0]
        a, b = ({entity: (x, y, r) for entity, x, y, r in room["positions"]} for room in (left, right))
        shared = a.keys() & b.keys()
        moved = sum(a[i] != b[i] for i in shared)
        counts["roster"] += a.keys() != b.keys()
        counts["position_multiset"] += Counter(a.values()) != Counter(b.values())
        counts["common_soldiers"] += len(shared)
        counts["different_positions"] += moved
        counts["rooms_with_movement"] += moved > 0
    return dict(counts)


def observe(stage: Path, client: Path, target: str, params: tuple) -> list[dict]:
    key, hash_input, game_input, cfg = params
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        res = run_single_process(target, cfg, Path(tmp), client, stage=stage, wire_only=True,
                                 pin_hash=hash_input, pin_chacha=game_input)
    require(res["saw_done"] and not res["forced_stop"] and res["detach_reason"] == ["process-terminated:None"]
            and not res["script_errors"] and "SCRIPT ERROR:" not in res["stdout"], f"failed {target} run {key}")
    trace = res["trace"]
    rooms = range(1, cfg["matches"] + 1)
    wanted = Counter((f"server#{i}", k) for i in rooms for k in ("hash16", "chacha32"))
    require(Counter((e["role"], e["kind"]) for e in trace["entropy"]) == wanted, "test inputs not applied")
    return [dict(case=key, **opening(trace["wire_frames"], i, cfg["soldiers"])) for i in rooms]


def registration_sites(so: Path) -> dict[str, int]:
    """Resolve actual debug constructors, including the prior lazy default for a negative control."""
    sites = {}
    for line in subprocess.check_output(["nm", "-C", str(so)], text=True).splitlines():
        addr, sep, name = line.partition(" t ")
        if not sep:
            continue
        if name == "<gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager>::new":
            tag = "player"
        elif name == "<gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager>::new":
            tag = "soldier"
        elif (name.startswith("<std::collections::hash::map::HashMap<u32, alloc::boxed::Box<dyn")
              and "gw2_rebuild::graphwar_event::GraphwarEvent" in name
              and name.endswith((">::new", ">::default"))):
            tag = "inner"
        else:
            continue
        require(tag not in sites, f"ambiguous {tag} constructor")
        sites[tag] = int(addr, 16)
    require(sites.keys() == {"inner", "player", "soldier"}, f"expected a debug build, got {sites.keys()}")
    return sites


def registration_order(trace: dict, role: str) -> tuple[list, list]:
    """Associate callback table construction with the following subscription ID."""
    order = []
    managers = []
    pending = 0
    events = [e for e in trace["lifecycle"] if e["role"] == role and e["kind"].startswith("registration_")]
    events.extend(e for e in trace["allocs"] if e["role"] == role and e["cat"] == "event_sub")
    for event in sorted(events, key=lambda e: e["seq"]):
        if event.get("kind") == "registration_inner":
            pending += 1
        elif "kind" in event:
            managers.append((event["kind"].removeprefix("registration_"), len(order), sum(n for _, n in order)))
        else:
            order.append((event["detail"]["event"], pending))
            pending = 0
    require(not pending, f"{role}: unmatched table creation")
    return order, managers


def check_registrations(stage: Path, client: Path) -> None:
    for target in ("original", "rebuilt"):
        # Count executions, without reading the contents of an inner table.
        sites = (dict(player=0x455410, soldier=0x455760, inner=0x3D4D36) if target == "original"
                 else registration_sites(client / "libgw2_rebuild.so"))
        with tempfile.TemporaryDirectory(dir=stage) as tmp:
            res = run_single_process(target, MID, Path(tmp), client, stage=stage, registration_sites=sites,
                                     pin_hash=SEED_A, pin_chacha=CHACHA_PIN)
        validate_result(res)
        for i in (1, 2):
            label = f"{target} server#{i}"
            order, managers = registration_order(res["trace"], f"server#{i}")
            missed = [(j + 1, name, n) for j, (name, n) in enumerate(order) if n != 1]
            print(label, "subscriptions", len(order), "tables", sum(n for _, n in order), managers)
            require(not missed, f"{label}: first five table count differences {missed[:5]}")
            require(len(order) == 88 and len(set(order[:44])) == len(set(order)) == 44 and
                    order[44:46] == [("new_connection_event", 1), ("entity_removed_event", 1)] and
                    managers == [("player", 44, 44), ("soldier", 46, 46)], f"{label}: changed registration order")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--registrations", action="store_true", help="Count callback table constructions in a debug pair")
    mode.add_argument("--write", action="store_true", help="Write the original observations after paired validation")
    args = ap.parse_args()
    results, other = [], []
    with pair(args.client, snapshot_client=True) as (stage, _, client):
        if args.registrations:
            check_registrations(stage, client[-1])
            return
        for params in scenarios():
            expected = observe(stage, client[-1], "original", params)
            actual = observe(stage, client[-1], "rebuilt", params)
            other.extend(actual)
            print(params[0], [r["placement"] for r in actual], [r["turns"] for r in actual], flush=True)
            results.extend(expected)
    print("Paired rooms and differences:", compare_rooms(results, other))
    for left, right in zip(results, other, strict=True):
        require(left == right, f"first mismatch original={left}, rebuild={right}")
    encoded = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in results)
    if args.write:
        OUT.write_text(encoded)
    else:
        require(OUT.read_text() == encoded, "pinned Linux openings differ")
    print(f"{len(results)} rooms, {sum(r['notifications'] for r in results)} normalized notifications per build")


if __name__ == "__main__":
    main()
