#!/usr/bin/env python3
"""Check the campaign probe's two request payloads against Linux submit callbacks.

The mock Godot buttons register the original callbacks. Supply the active player,
turn and mode to a separate client, then serialize queued events without sockets.
This covers the callback boundary, not Godot text entry or campaign navigation.
"""

import argparse

from campaign_function_rules import CASES, HUMAN, check, requests
from input_delivery_oracle import Delivery, DrawOracle, registrations


def verify(tables, mode, simultaneous, turn):
    g = Delivery(tables, 2)
    players = [(HUMAN, 18)]
    active = [(HUMAN, 91)] if turn else []
    if simultaneous:
        players.append((94, 18))
        active.append((94, 95))
    g.prepare("SimultaneousTurns" if simultaneous else "SequentialTurns", players, active)
    if simultaneous:
        DrawOracle.bot_keys(g, [94])
    g.remote_event("FunctionModeInfo", function_mode=mode)
    g.remote_event("GameStateInfo", game_state="WaitingForFunctions")
    for text in CASES:
        edit = g.send("edit", text)
        submit = g.send("submit", "fire")
        check(edit["cached"] == submit["cached"] == text)
        if not turn:
            check(edit["added"] == submit["added"] == [])
            continue
        pair = submit["added"]
        check([tag for tag, _ in pair] == [34, 32] and edit["added"] == pair[:1], pair)
        payloads = [wire.encode() for _, wire in pair]
        framed = b"".join(len(p).to_bytes(2, "big") + p for p in payloads)
        check(framed == requests(HUMAN, text), pair)
    print(
        mode,
        "simultaneous" if simultaneous else "sequential",
        "turn" if turn else "no turn",
        len(CASES),
        "matched",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream assertions")
    tables = registrations()
    for mode in ("NormalFunction", "DiffEqFunction"):
        verify(tables, mode, False, True)
    verify(tables, "NormalFunction", True, True)
    verify(tables, "NormalFunction", False, False)


if __name__ == "__main__":
    main()
