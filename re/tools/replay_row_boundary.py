#!/usr/bin/env python3
"""Exercise replay list rows beyond 64 KiB in the original Linux controller.

Synthesized JSONL only. Use Screen's emulated Godot boundary for the directory,
file, scene and textures. Keep the real gzip decoder, JSON deserializer,
event fold and mode selection. Never open a replay directory.
"""

import argparse
import gzip
import json
import struct

from unicorn.x86_const import UC_X86_REG_R14 as R14, UC_X86_REG_RSP as SP

from replay_control_oracle import Screen, event, named

CAP = 65536
NAME = "1767225600"


def encode(events):
    return b"".join(
        (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        for row in events
    )


def sample():
    first = [
        named("First"),
        event("AxisMode", "axis_mode", "OnlyMain"),
        event("FunctionMode", "function_mode", "NormalFunction"),
        event("TurnMode", "turn_mode", "SequentialTurns"),
        event("TimeMode", "time_mode", "Timer2m"),
        event("TurnLimit", "turn_limit", 17),
    ]
    last = [
        named("Last 甲"),
        event("AxisMode", "axis_mode", "NoAxis"),
        event("FunctionMode", "function_mode", "DiffEqFunction"),
        event("TurnMode", "turn_mode", "SimultaneousTurns"),
        event("TimeMode", "time_mode", "TimerInf"),
        event("TurnLimit", "turn_limit", None),
    ]
    head = encode(first)
    tick = encode([{"event": {"Tick": {"current_tick": 1}}, "tick": 1}])
    count, gap = divmod(CAP - len(head), len(tick))
    # Whitespace immediately before a newline keeps the final row valid JSON.
    head += tick * count
    head = head[:-1] + b" " * gap + b"\n"
    assert len(head) == CAP
    return head, encode(last), encode(first)


def execute(screen, text, level, *, drop_row=False):
    data = gzip.compress(text, compresslevel=level, mtime=0)
    assert (len(data) > CAP) == (level == 0)
    screen.storage = {NAME: data}
    screen.update([NAME])
    screen.vectors = []
    screen.visits = []
    row = screen.process()
    ((start, count),) = screen.vectors
    assert count == text.count(b"\n")
    assert screen.visits == [start + 80 * i for i in range(count)]
    assert screen.process() is None
    assert screen.update([]) == int(not drop_row)
    assert row["result"] == ("empty" if drop_row else "added")
    print(
        "plain",
        len(text),
        "gzip",
        len(data),
        "vector/visits",
        count,
        row["game"],
        row["modes"],
        row["icons"],
        row["text"],
    )
    return row


def check(row, game, modes, limit):
    assert row["game"] == game and row["modes"] == modes
    # These are the initial set_button_icon keys. Screen also checks that
    # the timer icon is cleared when the turn limit replaces it with text.
    assert row["icons"] == modes
    assert row["turn_limit"] == limit and row["text"] == (
        None if limit is None else str(limit)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    screen = Screen()

    def loaded(uc, _):
        cap, ptr, length = struct.unpack("<3Q", screen.rd(uc.reg_read(SP) + 0x198, 24))
        assert 0 < length <= cap
        screen.vectors.append((ptr, length))

    def visit(uc, _):
        screen.visits.append(uc.reg_read(R14) - 80)

    screen.trace(0x4C70F7, loaded)
    screen.trace(0x4C7553, visit)
    head, tail, reset = sample()
    before = ("First", [1, 0, 0, 2], 17)
    after = ("Last 甲", [0, 1, 1, 5], None)
    short = execute(screen, head, 9)
    full = execute(screen, head + tail, 9)
    stored = execute(screen, head + tail, 0)
    check(short, *before)
    check(full, *after)
    assert stored == full
    # The last event for each field wins in file order, even at a lower tick.
    reset = reset.replace(b'"tick":1', b'"tick":0')
    assert reset.count(b'"tick":0') == 6
    check(execute(screen, head + tail + reset, 9), *before)
    empty = execute(screen, head + tail + encode([named("")]), 9, drop_row=True)
    assert empty["game"] == "" and empty["modes"] == after[1]
    assert empty["icons"] == [None] * 4 and empty["text"] is None
    print("PASS five synthetic Linux replay-list cases")


if __name__ == "__main__":
    main()
