"""Cross-check the local bot's first handoff independently of the fixed-frame run."""

from dataclasses import replace
import errno
import json

import bot_opening_scene as bot
from hashmap_echo_stack import ECHO, RESET, RX, check_path
from hashmap_order_analysis import expand_canonical
from id_lifetime_analysis import require
from room_opening_scene import notifications, opening


def scenario(spec, mode, stack=False):
    require(spec.name == "p3_bot_case1" and spec.driver_cfg == bot.CONFIG
            and spec.bot_inputs == bot.inputs(1) and spec.seed == bot.SEED_B
            and spec.chacha == bot.CHACHA_PIN, "expected the unchanged first bot case")
    require(mode in ("passive", "peek", "delay"), "unknown handoff diagnostic")
    cfg = bot.configuration(1, False)
    require(cfg == dict(bot.CONFIG, wait_for_bot_handoff=True), "unexpected handoff driver")
    return replace(spec, driver_cfg=dict(cfg, handoff_probe=mode, handoff_stack=stack,
                                         handoff_frames=35 if mode == "delay" else 5))


def phase(data, tag):
    [event] = [e for e in data["lifecycle"] if e["kind"] == "phase_mark" and e["tag"] == tag]
    require(event["role"] == "main", "unexpected driver thread")
    return event["seq"]


def endpoint(row):
    epoch = row.get("fd_epoch")
    require(type(epoch) is int and epoch >= 0, "missing or invalid connection epoch")
    fd, tid = row["fd"], row["tid"]
    require(type(fd) is int and fd >= 3 and type(tid) is int and tid > 0, "invalid endpoint")
    return fd, tid, epoch


def streams(frames, index):
    server = f"server#{index}"
    for role in ("main", server):
        require(len({endpoint(r) for r in frames if r["role"] == role}) == 1,
                "missing or ambiguous room endpoint")

    def records(role, direction):
        return [f["raw"] for f in frames if f["role"] == role and f["dir"] == direction
                and next(iter(json.loads(f["raw"]))) not in ("Tick", "TickReply", "TickRequest")]

    sent, received = records(server, "tx"), records("main", "rx")
    requests = records("main", "tx")
    require(requests and requests == records(server, "rx"), "request stream differs before exit")
    require(sent and received and sent[:len(received)] == received, "out of order room notifications")
    if index == 2:
        require(sent == received, "second room receive tail missing")
    else:
        require(len(sent) - len(received) in (0, 1), "missing more than the input echo")
        require(requests[-1] == RESET and sent[-1] == ECHO, "missing input reset or echo")
    return sent, received, requests


def check_owner(received, request):
    """The two players in this fixture share the connection assigned by this room."""
    rows = [json.loads(raw) for raw in received]
    [conn] = [e["NewConnection"]["connection_id"] for e in rows if "NewConnection" in e]
    require(type(conn) is int and 0 < conn < 2**32, "invalid connection ID")
    for player in (229, 232):
        ids = [p["connection_id"] for e in rows if (p := e.get("PlayerInfo")) and p["player_id"] == player]
        require(ids and all(type(i) is int and i == conn for i in ids), "unexpected player owner")
    expected = {"ConnectionRemoved": {"connection_id": conn, "reason": None}}
    require(request == json.dumps(expected, separators=(",", ":")), "unexpected quit request")


def delayed_tail(probe):
    """The bot handoff may be complete while an unconsumed clock reply remains."""
    n, error, tail = probe["n"], probe["errno"], bytes(probe["bytes"])
    if n == -1:
        require(error == errno.EAGAIN and not tail, "failed delayed peek")
        return
    require(error == 0 and 0 <= n <= 75 and n == len(tail), "invalid delayed peek")
    while tail:
        size = int.from_bytes(tail[:2], "big")
        require(size > 0 and len(tail) >= size + 2, "partial delayed packet")
        row = json.loads(tail[2:size + 2])
        require(isinstance(row, dict) and list(row) in (["Tick"], ["TickReply"], ["TickRequest"]),
                "unexpected delayed notification")
        tail = tail[2 + size:]


def check_cut(sent, received, probes, mode):
    """A peek can locate a queued packet. Never add one to an observed read count."""
    if mode == "passive":
        require(not probes, "unexpected probe")
        return
    [probe] = probes
    if mode == "delay":
        require(received == sent, "delayed exit still missing a notification")
        delayed_tail(probe)
        return
    require(mode == "peek" and received == sent[:-1], "did not reproduce the unread echo")
    body = sent[-1].encode("latin1")  # feedWire keeps one code unit per byte.
    packet = len(body).to_bytes(2, "big") + body
    require(len(packet) == probe["n"] == 75 and probe["errno"] == 0
            and bytes(probe["bytes"]) == packet, "unread bytes do not match the final echo")


def observe_exit(data):
    """Follow the first connection beyond the exit marker to the actual quit command."""
    lo = phase(data, "m1_play_active")
    mark = phase(data, "m1_before_exit")
    hi = phase(data, "m1_exited_to_lobby")
    main = [r for r in data["wire_frames"] if r["role"] == "main" and lo < r["seq"] < hi]
    [reset] = [r["seq"] for r in main if r["dir"] == "tx" and r["raw"] == RESET]
    [quit_] = [r["seq"] for r in main if r["dir"] == "tx" and r["raw"].startswith('{"ConnectionRemoved":')]
    require(lo < reset < mark < quit_ < hi, "misordered handoff")
    require(len({endpoint(r) for r in main}) == 1, "changed main endpoint")
    reads = [r for r in main if r["dir"] == "rx" and r["seq"] > reset and r["raw"] == ECHO]
    target = data["target"]
    events = data["ledgers"]["main"]["events"]
    maps = [e for e in events if reset < e["seq"] < quit_]
    pending = data.get("echo_paths")
    if not reads:
        require(not maps and (not pending or not pending[1]), "constructors without echo")
        print(target, "no application read of the complete echo through exit request", flush=True)
        return "unread"
    [read] = reads
    require(read["seq"] < quit_, "application read after exit request")
    tags = {ordinal: tag for ordinal, tag, *_ in expand_canonical(target, events)}
    require([tags[e["ordinal"]] for e in maps] == RX, "unexpected map sequence")
    for e in maps:
        require(e["role"] == "main" and data["ledgers"]["main"]["tid"] == read["tid"] and e["delta"] == 1
                and read["seq"] < e["seq"] and e["phase"] == read["phase"]
                and not e["polling_rx"] and not e["resub"], "unexpected constructor context")
    detail = ""
    if pending:
        (entries, candidates), captured = pending
        require([m["seq"] for m in maps] == [c["seq"] for c in captured], "misplaced or absent stack")
        path = captured[0]["echo_path"]
        require(all(m["echo_path"] == path and m["tid"] == read["tid"] for m in captured),
                "different callers within group")
        detail = check_path(target, entries, candidates, path)
    side = "before" if read["seq"] < mark else "after"
    print(target, "echo", side, "exit mark, non-polling group", maps[0]["ordinal"], detail, flush=True)
    return side


def check(data, mode):
    [truth] = [r for r in map(json.loads, bot.OUT.read_text().splitlines()) if r["case"] == 1]
    start = phase(data, "m1_start_pressed")
    end = phase(data, "m1_before_exit")
    search = [r for r in data["lifecycle"] if r["kind"].startswith("search_")]
    inputs = bot.inputs(1)
    require([e["kind"] for e in search] == ["search_enter"] + ["search_input"] * len(inputs)
            + ["search_leave"] and all(start < e["seq"] < end for e in search),
            "incomplete first search before exit")
    require([(e["index"], e["test_input"]) for e in search[1:-1]] == list(enumerate(inputs)),
            "unexpected search inputs")
    probes = [r for r in data["lifecycle"] if r["kind"] == "unread_tail"]
    observe_exit(data)
    for i in (1, 2):
        enter = phase(data, f"m{i}_create_game_pressed")
        stop = phase(data, f"m{i}_before_exit")
        leave = phase(data, f"m{i}_exited_to_lobby")
        require(enter < stop < leave, "out-of-order exit")
        frames = [r for r in data["wire_frames"] if enter < r["seq"] < stop]
        tx, rx, up = streams(frames, i)
        if i == 1:
            events = notifications(frames, 1)
            bot.check_handoff(events)
            require(bot.shot(events) == truth["first"], "first turn differs from bot fixture")
            main = next(f for f in frames if f["role"] == "main")
            [removal] = [f["raw"] for f in data["wire_frames"] if stop < f["seq"] < leave
                         and f["role"] == "main" and f["dir"] == "tx"
                         and f["raw"].startswith('{"ConnectionRemoved":')]
            check_owner(rx, removal)
            for r in probes:
                require(stop < r["seq"] < leave and endpoint(r) == endpoint(main)
                        and r["role"] == "main", "probe on another endpoint")
                require(not any(stop < f["seq"] < r["seq"] and f["role"] == "main" and f["dir"] == "rx"
                                for f in data["wire_frames"]), "post-exit read before close")
            check_cut(tx, rx, probes, mode)
        else:
            require(opening(frames, 2, bot.CONFIG["soldiers"]) == truth["second"],
                    "second room differs from bot fixture")
        peek = probes[0]["n"] if i == 1 and probes else "off"
        print(data["target"], mode, i, "tx", len(tx), "rx", len(rx), "requests", len(up),
              "peek", peek, flush=True)
