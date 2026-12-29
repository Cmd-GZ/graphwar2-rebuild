#!/usr/bin/env python3
"""Compare one simultaneous turn and the next bot submission in each of two local Linux rooms."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile

from bot_opening_scene import digest, inputs, worker_entry
from godot_pair import REPO_ROOT, pair
from id_lifetime_analysis import require, u32
from id_lifetime_cases import CHACHA_PIN, SEED_A, matrix
from id_lifetime_evidence import validate_capture, validate_result
from id_lifetime_probe import DEFAULT_CLIENT, run_single_process
from room_opening_scene import notifications


OUT = REPO_ROOT / "re/fixtures/paired_turn_truth.jsonl"
BASE, = [c.config for c in matrix() if c.run_id == "g4c_paired_1turn"]
# A frame count alone does not prove the second bot actually submitted.
CONFIG = dict(BASE, play_wait_frames=345)
CASES = (1, 2)
STATES = ["Setup", "WaitingForFunctions", "CalculatingResults", "SynchronizingResults",
          "ExecutingResults", "WaitingForFunctions"]


def play(stage, client, target, case, wire_only):
    entry = 0x438780 if target == "original" else worker_entry(client / "libgw2_rebuild.so")
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        return run_single_process(target, CONFIG, Path(tmp), client, stage=stage, wire_only=wire_only,
                                  pin_hash=SEED_A, pin_chacha=CHACHA_PIN, trace_ticks=True,
                                  bot_test=(entry, inputs(case)[:4]))


def messages(trace, room, *, outgoing):
    """Cross-check both ends of the same connection before comparing clients."""
    server = f"server#{room}"
    sender, receiver = (server, "main") if outgoing else ("main", server)
    frames = [x for x in trace["wire_frames"] if x["role"] == server or
              (x["role"] == "main" and x["phase"].startswith(f"m{room}_"))]

    endpoints = {}
    for row in frames:
        fd, epoch, role = row.get("fd"), row.get("fd_epoch"), row["role"]
        require(type(fd) is int and fd > 2 and type(epoch) is int and epoch >= 0,
                f"room {room}: missing or invalid endpoint")
        require(endpoints.setdefault(role, (fd, epoch)) == (fd, epoch),
                f"room {room}: {role} connection changed")
    require(len(set(endpoints.values())) == 2, f"room {room}: expected two distinct endpoints")

    def side(role, direction):
        return [x for x in frames if x["role"] == role and x["dir"] == direction]

    tx, rx = side(sender, "tx"), side(receiver, "rx")
    pairs = []
    for a, b in zip(tx, rx, strict=True):
        require(a["raw"] == b["raw"], f"room {room}: unmatched send and receive")
        (key, payload), = json.loads(a["raw"]).items()
        pairs.append((key, payload, a, b))
    return pairs


def timing(active, execution, receipt, deadlines):
    """Compare in the local server clock. Leave wall time and client ticks out of the equality test."""
    start, finish = deadlines
    for deadline, sent in deadlines:
        require(deadline == u32(sent) + 3600, "timer does not start at the observed tick")
    require(u32(receipt) == u32(execution) and active == execution + 60, "confirmation to activation")
    require(start[1] < receipt and finish[1] > active, "turn clock order")
    return finish[1] - active


def relative(events, active):
    offsets = dict(FunctionActive="active_tick", EffectInfo="start_tick", QueueDestroyObstacle="tick")
    return [[k, dict(v, **{offsets[k]: v[offsets[k]] - active}) if k in offsets else v] for k, v in events]


def inspect_room(trace, room, replay):
    server = f"server#{room}"
    requests = messages(trace, room, outgoing=False)
    sent = messages(trace, room, outgoing=True)
    events = notifications(trace["wire_frames"], room)

    def values(key):
        return [v for k, v in events if k == key]

    require([e["game_state"] for e in values("GameStateInfo")] == STATES, "incomplete turn")
    deadlines = [(v["end_of_turn_tick"], tx["last_tick"]) for k, v, tx, _ in sent if k == "EndOfTurnInfo"]
    first_wait, _ = [rx for k, v, _, rx in sent if k == "GameStateInfo" and v["game_state"] == STATES[1]]
    first_bot, human, next_bot = [(v, tx, rx) for k, v, tx, rx in requests if k == "FunctionFireRequest"]
    (ack_tx, ack_rx), = [(tx, rx) for k, _, tx, rx in requests if k == "FunctionsCalculated"]
    activation, _ = [tx for k, _, tx, _ in sent if k == "FunctionActive"]
    results = [e for e in trace["lifecycle"] if e["role"] == server and e["kind"] == "execute_results_enter"
               and ack_rx["seq"] < e["seq"] < activation["seq"]]
    execute, = results
    active, = {e["active_tick"] for e in values("FunctionActive")}
    span = timing(active, execute["last_tick"], ack_rx["last_tick"], deadlines)

    arrivals = [rx["seq"] for k, _, _, rx in sent if k == "TurnInfo"]
    start1, start2 = max(arrivals[:2]), max(arrivals[2:])
    draws = [e["seq"] for e in trace["lifecycle"] if e["kind"] == "search_input"
             and e["phase"].startswith(f"m{room}_")]
    if not (len(draws) == 2 and start1 < draws[0] < first_bot[1]["seq"] < human[1]["seq"] <
            ack_tx["seq"] < start2 < draws[1] < next_bot[1]["seq"]):
        turns = [(v["player_id"], v["soldier_id"], rx["seq"], rx.get("last_tick"))
                 for k, v, _, rx in sent if k == "TurnInfo"]
        workers = [(e["kind"], e["seq"], e.get("tid"), e["phase"]) for e in trace["lifecycle"]
                   if e["kind"] in ("search_enter", "search_input", "search_leave")]
        fires = [(v["player_id"], tx["seq"]) for k, v, tx, _ in requests if k == "FunctionFireRequest"]
        raise ValueError(f"room {room}: search outside the expected turn: "
                         f"turns={turns}, workers={workers}, fires={fires}, ack={ack_tx['seq']}")
    bot, player = first_bot[0]["player_id"], human[0]["player_id"]
    t1, t2 = [dict((v["player_id"], v["soldier_id"]) for v in part)
              for part in (values("TurnInfo")[:2], values("TurnInfo")[2:])]
    fired = [e["soldier_id"] for e in values("FunctionFire")]
    require(next_bot[0]["player_id"] == bot and fired == [t1[bot], t1[player], t2[bot]],
            "wrong simultaneous or subsequent shooter")
    for k in ("FunctionPoints", "FunctionActive"):
        require(sorted(e["owner_id"] for e in values(k)) == sorted(fired[:2]), f"wrong {k} owners")
    roster = list(dict.fromkeys(e["soldier_id"] for e in values("SoldierInfo")))
    effects = [[e["effect_id"], e["start_tick"] - active] for e in values("EffectInfo")]
    require(not values("LifeQueuedDeath") and len(effects) == 2 and
            all(e["effect_type"] == "ExplosionEffect" for e in values("EffectInfo")), "unexpected shot outcome")
    require(roster == replay["soldiers"] and [e[0] for e in effects] == [e["id"] for e in replay["effects"]],
            "recorded roster or effects differ")
    commands = [[k, v] for k, v, _, _ in requests if k.startswith("Function")]
    report = dict(room=room, soldiers=roster, fired=fired, effects=effects, next_turn=span,
                  functions=[v["function"] for k, v in commands if k == "FunctionUpdateRequest" and
                             v["player_id"] == bot], commands=digest(commands),
                  notifications=len(events), sha256=digest(relative(events, active)))
    clocks = [deadlines[0][1], first_wait["last_tick"], human[1]["last_tick"], human[2]["last_tick"],
              ack_tx["last_tick"], ack_rx["last_tick"], execute["last_tick"], active]
    return report, clocks


def summarize(result, case, wire_only=False):
    require(result["driver_cfg"] == CONFIG and result["pin_hash"] == SEED_A and
            result["pin_chacha"] == CHACHA_PIN, "wrong room configuration")
    validate = validate_capture if wire_only else validate_result
    validate(result, search_inputs=inputs(case)[:4], draws_per_worker=1)
    trace = result["trace"]
    expected = Counter((role, kind) for role in ("server#1", "server#2") for kind in ("hash16", "chacha32"))
    require(Counter((e["role"], e["kind"]) for e in trace["entropy"]) == expected, "different server inputs")
    require(len(result["replays"]) == 2, "expected two room saves")
    rooms, clocks = zip(*(inspect_room(trace, i, save) for i, save in enumerate(result["replays"], 1)))
    row = dict(case=case, rooms=list(rooms))
    if not wire_only:
        a = result["analysis"]
        exits = []
        for room in rooms:
            server = a["per_server"][f"server#{room['room']}"]
            require(server["soldiers"] == room["soldiers"] and not server["effect_hit"] and
                    server["effect_explosion"] == [e[0] for e in room["effects"]], "ID and packet disagreement")
            order = server["entity_removed_cb_order"]
            removed = server["effect_remove_death"]
            require(sorted(order[:2]) == ["gsm", "soldier_mgr"] and order == order[:2] * (len(order) // 2)
                    and len(removed) == (len(room["soldiers"]) if order[0] == "gsm" else 0),
                    "unexpected removal callback order or effect count")
            exits.append(dict(first=order[0], removed=removed))
        row["allocations"] = dict(sha256=digest(a["allocation_order"]), final=a["counter_final"], exits=exits)
    return row, list(clocks)


def first_field(a, b):
    """Use the same JSON distinctions as digest, including 0 versus 0.0."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                return [key]
            if digest(a[key]) != digest(b[key]):
                return [key, *first_field(a[key], b[key])]
    elif isinstance(a, list) and isinstance(b, list):
        for i, (x, y) in enumerate(zip(a, b)):
            if digest(x) != digest(y):
                return [i, *first_field(x, y)]
        if len(a) != len(b):
            return [min(len(a), len(b))]
    return []


def allocation_diff(a, b):
    """Use the returned counter, not the order of trace callbacks."""
    def roles(order):
        per_role = {}
        for _, category, role in order:
            per_role.setdefault(role, []).append(category)
        return per_role

    bad = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    bad.extend(range(min(len(a), len(b)), max(len(a), len(b))))
    if not bad:
        return None
    index = bad[0]
    window = slice(max(0, index - 3), index + 5)
    return dict(index=index, different=len(bad), last=bad[-1],
                same_categories_by_role=roles(a) == roles(b),
                original=a[window], rebuilt=b[window])


def diagnostic_streams(result, room):
    trace = result["trace"]
    requests = [p for p in messages(trace, room, outgoing=False) if p[0].startswith("Function")]
    sent = [p for p in messages(trace, room, outgoing=True) if p[0] != "TickReply"]
    events = notifications(trace["wire_frames"], room)
    active, = {v["active_tick"] for k, v in events if k == "FunctionActive"}
    draws = [[e["index"], e["test_input"]] for e in trace["lifecycle"]
             if e["kind"] == "search_input" and e["phase"].startswith(f"m{room}_")]
    stimulus = [result["driver_cfg"], result["pin_hash"], result["pin_chacha"], draws]
    return stimulus, {"commands": ([[k, v] for k, v, _, _ in requests], requests),
                      "notifications": (relative(events, active), sent)}


def stamp(frame):
    return {k: frame.get(k) for k in ("role", "seq", "tid", "phase", "fd", "fd_epoch", "last_tick", "tick_call", "t_ms")}


def after_confirmation(result, room, streams):
    """Retain callback observations only. Each process has its own sequence and clocks."""
    ack = next(((tx, rx) for k, _, tx, rx in streams["commands"][1] if k == "FunctionsCalculated"), None)
    if ack is None:
        return {}
    # A send callback can return after the corresponding receive. Use each sender's own boundary.
    boundary = dict(commands=ack[0]["seq"], notifications=ack[1]["seq"])
    window = {"workers": [dict(kind=e["kind"], **stamp(e)) for e in result["trace"]["lifecycle"]
                          if e["kind"] in ("search_enter", "search_input", "search_leave")
                          and e["phase"].startswith(f"m{room}_") and e["seq"] > boundary["commands"]]}
    for name, (_, pairs) in streams.items():
        window[name] = []
        for index, (tag, v, tx, rx) in enumerate(pairs):
            if tx["seq"] <= boundary[name] or tag not in (
                "TurnCountInfo", "TurnInfo", "EndOfTurnInfo", "GameStateInfo", "FunctionUpdateRequest",
                "FunctionFireRequest", "FunctionInfo", "FunctionFire",
            ):
                continue
            ids = {k: v[k] for k in ("player_id", "soldier_id", "owner_id") if k in v}
            if tag == "TurnCountInfo":
                ids["turn_count"] = v["turn_count"]
            if tag == "GameStateInfo":
                ids["game_state"] = v["game_state"]
            if "function" in v:
                ids["empty"] = v["function"] == ""
            window[name].append(dict(index=index, tag=tag, **ids, tx=stamp(tx), rx=stamp(rx)))
    window["tick_runs"] = {
        "main": tick_runs(window, "main", "tx", "rx"),
        "server": tick_runs(window, f"server#{room}", "rx", "tx"),
    }
    return window


def tick_runs(window, role, command_side, notice_side):
    """Order wire observations on one thread by completed tick calls, never by wall time."""
    events = [(e[side], e) for name, side in (("commands", command_side), ("notifications", notice_side))
              for e in window[name]]
    if not events or len({s["tid"] for s, _ in events}) != 1:
        return None
    seqs = [s["seq"] for s, _ in events]
    if any(type(seq) is not int or seq < 0 for seq in seqs) or len(set(seqs)) != len(seqs):
        return None
    runs = []
    for s, event in sorted(events, key=lambda entry: entry[0]["seq"]):
        call, tick = s["tick_call"], s["last_tick"]
        if (s["role"] != role or type(s["tid"]) is not int or type(call) is not int or call < 1
                or type(tick) is not int or not 0 <= tick <= 0xffffffff):
            return None
        if not runs or call > runs[-1]["tick_call"]:
            runs.append(dict(tick_call=call, last_tick=tick, events=[]))
        elif call != runs[-1]["tick_call"] or tick != runs[-1]["last_tick"]:
            return None
        runs[-1]["events"].append({k: v for k, v in event.items() if k not in ("tx", "rx")})
    return runs


def observed_ticks(window):
    runs = window.get("tick_runs")
    require(runs and runs.get("main") and runs.get("server"),
            "incomplete tick observations after confirmation")
    return runs


def diagnose(original, rebuilt, room, reference=None):
    inputs_a, a = diagnostic_streams(original, room)
    inputs_b, b = diagnostic_streams(rebuilt, room)
    diff = dict(room=room, same_driver_pins_and_draws=digest(inputs_a) == digest(inputs_b))
    if reference is not None:
        diff["digests"] = {
            name: dict(reference=reference[key], original=digest(a[name][0]), rebuilt=digest(b[name][0]))
            for name, key in (("commands", "commands"), ("notifications", "sha256"))
        }
    diff["after_confirmation"] = dict(original=after_confirmation(original, room, a),
                                      rebuilt=after_confirmation(rebuilt, room, b))

    def by_player(commands):
        groups = {}
        for key, value in commands:
            groups.setdefault(value.get("player_id"), []).append(digest([key, value]))
        return groups

    def context(events, pairs, index):
        def safe(event):
            return [event[0], {}] if event[0] in ("ChatMessage", "ChatMessageRequest") else event
        return [dict(event=safe(events[i]), tx=stamp(pairs[i][2]), rx=stamp(pairs[i][3]))
                for i in range(index, min(index + 3, len(events)))]

    for name, (left, lp) in a.items():
        right, rp = b[name]
        if digest(left) == digest(right):
            continue
        index, *field = first_field(left, right)
        if field:
            field[0] = ("tag", "payload")[field[0]]
        diff[name] = dict(index=index, field=field or ["missing_event"],
                          same_multiset=Counter(map(digest, left)) == Counter(map(digest, right)),
                          original=context(left, lp, index), rebuilt=context(right, rp, index))
        if name == "commands":
            diff[name]["same_order_per_player"] = by_player(left) == by_player(right)
    return diff


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    ap.add_argument("--wire-only", action="store_true", help="The optimized player inlines ID allocation")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    ap.add_argument("--explain-order", action="store_true",
                    help="show local tick runs and reconstruct both recorded first-room permutations")
    args = ap.parse_args()
    if args.explain_order and not args.check:
        ap.error("--explain-order requires --check")
    if args.write and args.wire_only:
        ap.error("use a debug build to verify allocation order before writing")
    history = {}
    allocation_history = {}
    if args.check:
        for line in OUT.read_text().splitlines():
            record = json.loads(line)
            allocation_history[record["case"]] = record["allocations"]
            for room in record["rooms"]:
                history[record["case"], room["room"]] = room
    rows = []
    print("Tick observations per room: start S/C, human fire C/S, confirmation C/S, execute S, active")
    with pair(args.client, snapshot_client=True) as (stage, _, client):
        for case in CASES:
            for target in ("original", "rebuilt"):
                wire = args.wire_only and target == "rebuilt"
                result = play(stage, client[-1], target, case, wire)
                row, clocks = summarize(result, case, wire)
                print(case, target, clocks, flush=True)
                if target == "original":
                    original = result
                    rows.append(row)
                else:
                    expected = dict(rows[-1])
                    if wire:
                        del expected["allocations"]
                    for left, right in zip(expected["rooms"], row["rooms"]):
                        reference = history.get((case, left["room"]))
                        if left != right or (reference is not None and left != reference):
                            detail = diagnose(original, result, left["room"], reference)
                            print(json.dumps(dict(case=case, **detail)), flush=True)
                    baseline = allocation_history.get(case)
                    observed = rows[-1]["allocations"]
                    if ((not wire and observed != row["allocations"]) or
                            (baseline is not None and observed != baseline)):
                        detail = None if wire else allocation_diff(
                            original["analysis"]["allocation_order"], result["analysis"]["allocation_order"])
                        print(json.dumps(dict(case=case, allocations=detail, historical=baseline,
                                              original=observed, rebuilt=row.get("allocations"))), flush=True)
                    require(row == expected, f"case {case}: original {expected}, rebuilt {row}")
                    if args.explain_order:
                        for target, capture in (("original", original), ("rebuilt", result)):
                            for item in row["rooms"]:
                                room = item["room"]
                                _, streams = diagnostic_streams(capture, room)
                                window = after_confirmation(capture, room, streams)
                                print("Observed tick runs", case, target, room, json.dumps(observed_ticks(window)))

                        from room_order_cases import check_turn
                        _, streams = diagnostic_streams(original, 1)
                        check_turn(streams["commands"][0], streams["notifications"][0], case=case)
    encoded = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    if args.write:
        OUT.write_text(encoded)
    else:
        require(OUT.read_text() == encoded, "observations differ from the reference")
    count = sum(r["notifications"] for row in rows for r in row["rooms"])
    print(f"{2 * len(rows)} rooms matched, {count} normalized notifications per build")


if __name__ == "__main__":
    main()
