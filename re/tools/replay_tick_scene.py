#!/usr/bin/env python3
"""Send the native room's ordered byte stream to two live Godot clients.

Use a loopback-only namespace. Wall time is real, so check ordering around
the correction rather than requiring a specific number of elapsed frames.
"""

import argparse
import json
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, isolated_home, pair
from remote_output_scene import ROOM_SETUP
from replay_save_collision import BASE, capture, disk, records, state, title

CUTS = (74, 75, 109, 110, 186, 187)

SCENE = (
    BASE
    + r"""
var incoming := PackedByteArray()
var requests = []

func drain(peer):
    if peer.poll() != OK:
        quit(4)
        return
    if peer.get_available_bytes():
        var got = peer.get_data(peer.get_available_bytes())
        if got[0] != OK:
            quit(4)
            return
        incoming.append_array(got[1])
    while incoming.size() >= 2:
        var n = 256 * incoming[0] + incoming[1]
        if incoming.size() < n + 2:
            return
        var item = JSON.parse_string(incoming.slice(2, n + 2).get_string_from_utf8())
        if typeof(item) != TYPE_DICTIONARY:
            quit(6)
            return
        if item.has("TickRequest"):
            if item != {"TickRequest": {}}:
                quit(7)
                return
            requests.append([Engine.get_process_frames(), Time.get_ticks_msec()])
        incoming = incoming.slice(n + 2)

"""
    + ROOM_SETUP
    + r"""    for i in 6:
        await process_frame
    drain(peer)
    requests.clear()
    if not snapshot().is_empty():
        quit(5)
        return
    send(peer, [{"GameStateInfo": {"game_state": "WaitingForFunctions"}}, {"TickReply": {"current_tick": 50}}])
    while requests.is_empty():
        await process_frame
        drain(peer)
    var extra_period = OS.get_environment("GW2_EXTRA_PERIOD") == "1"
    await create_timer(1.10 if extra_period else 0.30).timeout
    var stream = OS.get_environment("GW2_STREAM").hex_decode()
    var cut = int(OS.get_environment("GW2_CUT"))
    if peer.put_data(stream.slice(0, cut)) != OK:
        quit(3)
        return
    await create_timer(0.12).timeout
    if cut < stream.size() and peer.put_data(stream.slice(cut)) != OK:
        quit(3)
        return
    await create_timer(0.12).timeout
    send(peer, [{"GameStateInfo": {"game_state": "EndingGame"}}])
    while not visible("EndGamePopUp"):
        await process_frame
    drain(peer)
    if not incoming.is_empty():
        quit(8)
        return
    print("CAP ", JSON.stringify([requests, snapshot()]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
"""
    + AUDIO_CLEANUP
)


def validate(cut, requests, rows, functions, *, extra_period=False):
    assert cut in CUTS
    ticks = [item["tick"] for item in rows]
    expected_requests = 2 if extra_period else 1
    assert len(requests) == expected_requests, (
        "TickRequest count", cut, expected_requests, requests, ticks
    )
    expected = [
        state("Connecting"),
        state("Setup"),
        title("test"),
        state("WaitingForFunctions"),
        *functions,
        state("EndingGame"),
    ]
    # A changed integer field (e.g. 92 to 92.0) compares equal in Python.
    observed = [item["event"] for item in rows]
    assert json.dumps(observed, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True)
    connect, setup, name, waiting, a, b, end = ticks
    if extra_period:
        assert cut == 75 and a >= 120 and requests[1][1] > requests[0][1], (requests, ticks)
    assert 0 < connect <= setup == name and waiting == 50 and end > b
    if 75 <= cut < 110:
        assert a > 61 and b == 61
    elif 110 <= cut < 187:
        assert a == 61 and b > 61
    else:
        assert a == b == 61
    return (a, b, end)


def trial(work, role, program, data, functions, cut, *, extra_period=False):
    if extra_period:
        role += "-extra-period"
    home = work / f"{role}-{cut}"
    env = dict(isolated_home(home), GW2_STREAM=data.hex(), GW2_CUT=str(cut))
    env["GW2_EXTRA_PERIOD"] = "1" if extra_period else "0"
    requests, files = capture(home, program, env, work / "test.gd")
    assert len(files) == 1 and disk(home) == files
    ((name, blob),) = files.items()
    assert name.isdecimal()
    rows = records(bytes.fromhex(blob))
    try:
        times = validate(cut, requests, rows, functions, extra_period=extra_period)
    except AssertionError:
        # These times are when the room drained the stream, not client send times.
        print(role, cut, "requests", requests, "ticks", [r["tick"] for r in rows], flush=True)
        raise
    print(role, cut, "functions and end", times, "requests", requests, flush=True)


def main():
    from player_machine import player_elf_machines
    from replay_tick_stream import frames, room, stream

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, required=True, action="append")
    parser.add_argument("--extra-period", action="store_true",
                        help="also delay the 75-byte cut until a second sync request is due")
    args = parser.parse_args()
    clients = [p.resolve(strict=True) for p in args.client]
    if not __debug__ or set(player_elf_machines([c / "libgw2_rebuild.so" for c in clients]).values()) != {62}:
        parser.error("use assertions and distinct x86-64 Linux clients")
    data = stream(room(None))
    functions = [e for e in frames(data) if "FunctionInfo" in e]
    assert len(functions) == 2
    for i, client in enumerate(clients):
        with pair(client, snapshot_client=True) as (work, original, rebuilt):
            (work / "test.gd").write_text(SCENE)
            for cut in CUTS:
                if i == 0:
                    trial(work, "original", original, data, functions, cut)
                trial(work, client.name, rebuilt, data, functions, cut)
            if args.extra_period:
                if i == 0:
                    trial(work, "original", original, data, functions, 75, extra_period=True)
                trial(work, client.name, rebuilt, data, functions, 75, extra_period=True)
    print("PASS", len(CUTS), "cuts on original and", len(clients), "rebuilds")
    if args.extra_period:
        print("PASS second request on original and", len(clients), "rebuilds")


if __name__ == "__main__":
    main()
