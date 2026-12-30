#!/usr/bin/env python3
"""Check Linux history refresh at dispatch, at render time and across replay clients.

Use the real remote handler and subscriptions with local events. Panel toggles,
timer deadlines and the interval between two rendered frames are synthetic.
Intercept the label calls and stop before updating the pause and mode icons.
"""

import argparse
import gc
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE

from entity_ring_oracle import initial
from linux_oracle import _require as check
from panel_history import Panel
from player_machine import IP, module_getter


def signals(path, trace):
    m = Panel(path)
    tick, recv = (
        (0x46AA50, m.registry + 24)
        if m.ref
        else module_getter(
            m,
            "gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler",
            m.registry,
            m.client,
        )
    )
    clock = m.invoke(tick, recv)
    check(m.rq(clock) > 1 and m.rq(clock + 16) == 0, "clock")
    m.wr(clock, struct.pack("<Q", m.rq(clock) - 1))
    events, result = [], []

    def written(u, _, addr, size, val, data):
        events.append(
            (hex(u.reg_read(IP)), addr - m.ctrl, size, val & ((1 << (8 * size)) - 1))
        )

    for offset, width in [(0, 8), (136, 5)]:
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            written,
            begin=m.ctrl + offset,
            end=m.ctrl + offset + width - 1,
        )
    m.uc.ctl_flush_tb()
    check(m.u32(m.ctrl) == 0 and m.u32(clock + 88) == 0, "constructor state")

    def flags():
        return tuple(m.rd(m.ctrl + 136, 5))

    def sample(
        label, batch, *, fires=0, redraw=False, tick=None, target=None, toggle=False
    ):
        before = flags()
        schedule = m.rd(m.ctrl, 8)
        check(m.u32(m.ctrl) == int(target is not None), (label, "presence", schedule))
        if target is not None:
            check(m.u32(m.ctrl + 4) == target, (label, "target", schedule))
        events.clear()
        m.enqueue(batch)
        check(
            not events and flags() == before, (label, "before queue", events, flags())
        )
        m.invoke(m.pump, m.handler)
        ready = flags()
        check(
            [r[1:] for r in events] == [(139, 1, 1)] * fires,
            (label, "callback writes", events, ready),
        )
        check(ready[3] == int(bool(fires)), (label, "event bit", ready))
        if tick is not None:
            check(m.u32(clock + 88) == tick, (label, "time", m.u32(clock + 88)))
        callbacks = events.copy()
        events.clear()
        frame = m.frame(toggle=toggle)
        check(m.rd(m.ctrl, 8) == schedule, (label, "changed schedule"))
        check(not any(r[1] < 8 for r in events), (label, "wrote timer", events))
        check(flags()[2:4] == (0, 0), (label, "flags", flags()))
        check(
            frame.ops.count("clear") == int(redraw), (label, "clear", frame.ops, events)
        )
        if not redraw:
            check(
                not frame.ops and not frame.clones and not events,
                (label, "silent", events),
            )
        row = (
            label,
            before,
            ready,
            flags(),
            m.u32(clock + 88),
            frame.ops,
            frame.clones,
        )
        if trace:
            print(label, "event", callbacks, "frame", events, "ops", frame.ops)
        result.append(row)
        return frame.ops

    def name(t):
        return "NameInfo", dict(entity_id=7, name=t)

    def game(t):
        return "GameStateInfo", dict(game_state=t)

    def info(v):
        return "FunctionInfo", dict(owner_id=107, function="x", corrected_function=v)

    def time(t):
        return "TickReply", dict(current_tick=t)

    fire = "FunctionFire", dict(soldier_id=107)
    sample("setup", [*initial(), name("A")], redraw=True)
    sample("on", [], toggle=True, redraw=True)
    sample("silent", [])
    sample("raw", [info(None)], fires=1, redraw=True)
    sample("corrected", [info("x+2")], fires=1, redraw=True)
    sample("fired", [fire], fires=1, redraw=True)
    rows = sample("combined", [info("x+3"), fire, fire], fires=3, redraw=True)
    check(
        [entry[1] for entry in rows[1:]] == ["x", "x+3", "x+2"],
        "one redraw, newest correction first",
    )
    sample("silent2", [])
    sample("renamed", [name("B")])
    sample("color", [("ColorInfo", dict(entity_id=7, color=dict(r=204, g=7, b=179)))])
    sample("mode", [("FunctionModeInfo", dict(function_mode="DiffEqFunction"))])
    sample("same", [game("WaitingForFunctions")])
    sample("phase-cycle", [game("CalculatingResults"), game("WaitingForFunctions")])
    rows = sample("phase", [game("CalculatingResults")], redraw=True)
    check(
        [entry[:3] for entry in rows[1:]] == [("B", "x+3", 1), ("B", "x+2", 1)],
        "new display name and derivative mode on the next redraw",
    )
    sample("suspended", [game("WaitingForFunctions")], redraw=True)
    sample("pre-129", [time(129)], tick=129)
    m.wr(
        m.ctrl, struct.pack("<II", 1, 130)
    )  # synthetic scheduled refresh, not a game event
    sample("future", [name("C")], tick=129, target=130)
    due = sample("due", [time(130)], tick=130, target=130, redraw=True)
    same = sample("held", [], tick=130, target=130, redraw=True)
    later = sample("past", [name("D"), time(131)], tick=131, target=130, redraw=True)
    check(
        due == same and due[1][0] == "C" and later[1][0] == "D",
        "visible rename after expiry",
    )
    sample("hidden", [], target=130, toggle=True, redraw=True)
    sample("hidden-held", [], target=130, redraw=True)
    sample("rewound", [time(129)], tick=129, target=130)
    sample("hidden-info", [info(None)], target=130, fires=1, redraw=True)
    sample("removed", [("EntityRemoved", dict(entity_id=107))], target=130)
    sample("hidden-silent", [], target=130)
    sample("hidden-expired", [time(130)], target=130, redraw=True)
    return result


def recorder(m):
    get, recv = (
        (0x46B010, m.registry + 24)
        if m.ref
        else module_getter(
            m,
            "gw2_rebuild::function_history_recorder::FunctionHistoryRecorder",
            m.registry,
            m.client,
        )
    )
    ptr = m.invoke(get, recv)
    check(m.rq(ptr) > 1 and m.rq(ptr + 16) == 0 and m.rq(ptr + 48) == ptr, "recorder")
    m.wr(ptr, struct.pack("<Q", m.rq(ptr) - 1))
    return ptr


def restart(path, trace, schedule=None, pending=False, intermediate=False, queued=None):
    m = Panel(path)
    name = "NameInfo", dict(entity_id=7, name="Seven")
    newname = "NameInfo", dict(entity_id=7, name="Second")
    oldfunc = "FunctionInfo", dict(owner_id=107, function="x", corrected_function="x+1")
    fire = "FunctionFire", dict(soldier_id=107)
    first = recorder(m)
    m.feed([*initial(), name, oldfunc])
    first_calls = m.frame(toggle=True).ops
    check(
        [r[1] for r in first_calls[1:]] == ["x", "x+1"] and m.rq(first + 40) == 1,
        "seed",
    )
    if schedule is not None:
        m.wr(m.ctrl, struct.pack("<II", 1, schedule))
    if pending:
        m.feed([fire])
    old_queue = m.queue

    def backlog():
        return m.rq(old_queue + 48) + m.rq(old_queue + 72)

    check(backlog() == 0, "empty before queuing")
    if queued:
        m.enqueue([{"info": oldfunc, "fire": fire}[queued]])
        check(backlog() == 1 and m.rq(first + 40) == 1, "old queue not dispatched")
    flags = m.rd(m.ctrl + 136, 5)
    check(flags == bytes([1, 1, 0, int(pending), 2]), "before next client")
    prior = m.rd(m.ctrl, 144)
    m.open()
    m.registry = m.rq(m.client + 64)
    second = recorder(m)
    check(old_queue in m.frees and old_queue != m.queue, "new queue")
    check(
        first in m.frees and second != first and m.rq(second + 40) == 0,
        "fresh recorder",
    )
    check(prior == m.rd(m.ctrl, 144), "panel fields preserved")
    state = m.frame().ops if intermediate else []
    check(state == (["clear"] if intermediate else []), ("intermediate", state))
    m.feed([*initial(), newname])
    check(m.rq(second + 40) == 0, "old queue did not reach the new recorder")
    after = m.frame().ops
    check(
        after == (["clear"] if pending or schedule == 0 or intermediate else []),
        ("after", after),
    )
    m.feed([fire])
    fired = m.frame().ops
    check(fired == ["clear"] and m.rq(second + 40) == 0, "new client fire")
    m.feed(
        [("FunctionInfo", dict(owner_id=107, function="y", corrected_function="y+2"))]
    )
    recorded = m.frame().ops
    check(
        recorded[0] == "clear"
        and [row[:2] for row in recorded[1:]] == [("Second", "y"), ("Second", "y+2")]
        and m.rq(second + 40) == 1,
        ("new history", recorded),
    )
    if trace:
        print("reopen", (pending, intermediate, schedule, queued), state, after, fired)
    return state, after, fired, recorded


def restarts(path, trace):
    rows = []
    for kwargs in (
        {},
        {"pending": True},
        {"queued": "info"},
        {"queued": "fire"},
        {"queued": "info", "pending": True},
        {"intermediate": True},
        {"schedule": 0},
        {"schedule": 1},
    ):
        rows.append(restart(path, trace, **kwargs))
        gc.collect()
    return rows


def run(path, trace):
    frames = signals(path, trace)
    gc.collect()
    clients = restarts(path, trace)
    check((len(frames), len(clients)) == (27, 8), "incomplete comparison")
    return frames, clients


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player", nargs="+", action="extend", type=Path, required=True
    )
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    libraries = [path.resolve(strict=True) for path in args.player]
    check(len(set(libraries)) == len(libraries), "duplicate player paths")
    ref = run(None, args.trace)
    for path in libraries:
        check(run(path, args.trace) == ref, ("history transitions", path))
        print(
            f"Matched {len(ref[0])} frames and {len(ref[1])} client replacements: {path}"
        )


if __name__ == "__main__":
    main()
